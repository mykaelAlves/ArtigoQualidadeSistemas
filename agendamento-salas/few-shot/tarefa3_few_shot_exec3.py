"""Sistema de agendamento de salas e consultas."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum


DURACAO_MINIMA_MINUTOS = 30
DURACAO_MAXIMA_MINUTOS = 240
ANTECEDENCIA_SEM_PENALIDADE_HORAS = 24
ANTECEDENCIA_PENALIDADE_PARCIAL_HORAS = 2


class StatusReserva(Enum):
    """Estados possíveis no ciclo de vida de uma reserva."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class PenalidadeCancelamento(Enum):
    """Níveis de penalidade aplicáveis no cancelamento de reservas."""

    SEM_PENALIDADE = "sem_penalidade"
    PARCIAL = "parcial"
    INTEGRAL = "integral"


PERCENTUAL_PENALIDADE: dict[PenalidadeCancelamento, float] = {
    PenalidadeCancelamento.SEM_PENALIDADE: 0.0,
    PenalidadeCancelamento.PARCIAL: 0.5,
    PenalidadeCancelamento.INTEGRAL: 1.0,
}


class ErroAgendamento(Exception):
    """Exceção base para erros de regra de negócio do agendamento."""


class SalaNaoEncontradaError(ErroAgendamento):
    """Lançada quando a sala informada não está cadastrada."""


class ReservaNaoEncontradaError(ErroAgendamento):
    """Lançada quando a reserva informada não existe."""


class HorarioFuncionamentoError(ErroAgendamento):
    """Lançada quando a reserva extrapola o horário de funcionamento da sala."""


class DuracaoReservaError(ErroAgendamento):
    """Lançada quando a duração da reserva não respeita os limites permitidos."""


class CapacidadeExcedidaError(ErroAgendamento):
    """Lançada quando o número de participantes excede a capacidade da sala."""


class ConflitoHorarioError(ErroAgendamento):
    """Lançada quando há sobreposição com outra reserva ativa."""


class CancelamentoInvalidoError(ErroAgendamento):
    """Lançada quando uma reserva não pode ser cancelada."""


@dataclass(frozen=True)
class DadosSala:
    """Dados necessários para cadastrar uma sala ou consultório."""

    identificador: str
    nome: str
    capacidade: int
    horario_abertura: time
    horario_fechamento: time
    recursos: Iterable[str] = ()


@dataclass(frozen=True)
class Sala:
    """Representa uma sala ou consultório disponível para reservas."""

    identificador: str
    nome: str
    capacidade: int
    horario_abertura: time
    horario_fechamento: time
    recursos: tuple[str, ...] = ()

    def comporta_participantes(self, participantes: int) -> bool:
        """Verifica se a sala comporta a quantidade de participantes informada."""
        return 0 < participantes <= self.capacidade

    def dentro_do_funcionamento(self, hora_inicio: time, hora_fim: time) -> bool:
        """Verifica se a faixa está contida no horário de funcionamento."""
        return self.horario_abertura <= hora_inicio and hora_fim <= self.horario_fechamento


@dataclass(frozen=True)
class SolicitacaoReserva:
    """Parâmetros de entrada para criação de uma nova reserva."""

    sala_id: str
    solicitante: str
    data: date
    hora_inicio: time
    hora_fim: time
    participantes: int | None = None
    identificador: str | None = None


@dataclass(frozen=True)
class FaixaHorario:
    """Representa um intervalo contínuo de horário disponível."""

    inicio: time
    fim: time

    def __post_init__(self) -> None:
        if self.inicio >= self.fim:
            raise ValueError("O horário de início deve ser anterior ao de término.")

    def duracao_minutos(self) -> float:
        """Calcula a duração da faixa de horário em minutos."""
        duracao = datetime.combine(date.min, self.fim) - datetime.combine(
            date.min, self.inicio
        )
        return duracao.total_seconds() / 60.0


@dataclass
class Reserva:
    """Representa uma reserva de sala ou consultório em determinada data."""

    identificador: str
    sala_id: str
    solicitante: str
    data: date
    hora_inicio: time
    hora_fim: time
    participantes: int | None = None
    status: StatusReserva = StatusReserva.ATIVA
    cancelada_em: datetime | None = None
    penalidade_cancelamento: PenalidadeCancelamento | None = None
    percentual_penalidade: float = 0.0

    @property
    def ativa(self) -> bool:
        """Indica se a reserva permanece ativa."""
        return self.status == StatusReserva.ATIVA

    @property
    def inicio_em(self) -> datetime:
        """Retorna data e hora exatas de início da reserva."""
        return datetime.combine(self.data, self.hora_inicio)

    @property
    def fim_em(self) -> datetime:
        """Retorna data e hora exatas de término da reserva."""
        return datetime.combine(self.data, self.hora_fim)

    def duracao_minutos(self) -> float:
        """Calcula a duração total da reserva em minutos."""
        return (self.fim_em - self.inicio_em).total_seconds() / 60.0

    def sobrepoe(self, hora_inicio: time, hora_fim: time) -> bool:
        """Indica se a reserva sobrepõe total ou parcialmente outra faixa."""
        return self.hora_inicio < hora_fim and hora_inicio < self.hora_fim


class SistemaAgendamento:
    """Gerencia o cadastro de salas, reservas, cancelamentos e disponibilidade."""

    def __init__(
        self,
        duracao_minima_minutos: int = DURACAO_MINIMA_MINUTOS,
        duracao_maxima_minutos: int = DURACAO_MAXIMA_MINUTOS,
    ) -> None:
        if duracao_minima_minutos <= 0:
            raise ValueError("A duração mínima permitida deve ser positiva.")
        if duracao_maxima_minutos < duracao_minima_minutos:
            raise ValueError(
                "A duração máxima não pode ser inferior à duração mínima."
            )
        self._duracao_minima_minutos = duracao_minima_minutos
        self._duracao_maxima_minutos = duracao_maxima_minutos
        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}
        self._sequencia_reservas = 0

    def cadastrar_sala(self, dados: DadosSala) -> Sala:
        """Cadastra uma nova sala validando capacidade, recursos e funcionamento."""
        identificador = self._normalizar_texto(
            dados.identificador, "Identificador da sala"
        )
        if identificador in self._salas:
            raise ValueError(f"Sala {identificador} já está cadastrada.")

        nome = self._normalizar_texto(dados.nome, "Nome da sala")
        if dados.capacidade <= 0:
            raise ValueError("A capacidade da sala deve ser positiva.")
        if dados.horario_abertura >= dados.horario_fechamento:
            raise ValueError(
                "O horário de abertura deve ser anterior ao de fechamento."
            )

        recursos = self._normalizar_recursos(dados.recursos)
        sala = Sala(
            identificador=identificador,
            nome=nome,
            capacidade=dados.capacidade,
            horario_abertura=dados.horario_abertura,
            horario_fechamento=dados.horario_fechamento,
            recursos=recursos,
        )
        self._salas[identificador] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Retorna a sala cadastrada pelo identificador."""
        identificador = self._normalizar_texto(sala_id, "Identificador da sala")
        sala = self._salas.get(identificador)
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala {identificador} não encontrada.")
        return sala

    def criar_reserva(self, solicitacao: SolicitacaoReserva) -> Reserva:
        """Cria uma reserva validando regras da sala, duração e conflitos."""
        sala = self.obter_sala(solicitacao.sala_id)
        solicitante = self._normalizar_texto(solicitacao.solicitante, "Solicitante")
        self._validar_solicitacao_reserva(sala, solicitacao)

        identificador = self._definir_identificador_reserva(solicitacao.identificador)
        reserva = Reserva(
            identificador=identificador,
            sala_id=sala.identificador,
            solicitante=solicitante,
            data=solicitacao.data,
            hora_inicio=solicitacao.hora_inicio,
            hora_fim=solicitacao.hora_fim,
            participantes=solicitacao.participantes,
        )
        self._reservas[identificador] = reserva
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Retorna uma reserva registrada pelo identificador."""
        identificador = self._normalizar_texto(
            reserva_id, "Identificador da reserva"
        )
        reserva = self._reservas.get(identificador)
        if reserva is None:
            raise ReservaNaoEncontradaError(
                f"Reserva {identificador} não encontrada."
            )
        return reserva

    def cancelar_reserva(
        self,
        reserva_id: str,
        momento_cancelamento: datetime,
    ) -> Reserva:
        """Cancela uma reserva ativa aplicando a política de antecedência."""
        reserva = self.obter_reserva(reserva_id)
        if not reserva.ativa:
            raise CancelamentoInvalidoError(
                f"Reserva {reserva.identificador} já foi cancelada."
            )
        if momento_cancelamento >= reserva.fim_em:
            raise CancelamentoInvalidoError(
                f"Reserva {reserva.identificador} já foi encerrada."
            )
        if momento_cancelamento >= reserva.inicio_em:
            raise CancelamentoInvalidoError(
                f"Reserva {reserva.identificador} já foi iniciada."
            )

        antecedencia = reserva.inicio_em - momento_cancelamento
        penalidade = self._calcular_penalidade_cancelamento(antecedencia)

        reserva.status = StatusReserva.CANCELADA
        reserva.cancelada_em = momento_cancelamento
        reserva.penalidade_cancelamento = penalidade
        reserva.percentual_penalidade = PERCENTUAL_PENALIDADE[penalidade]
        return reserva

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data: date,
        duracao_minima_minutos: int | None = None,
    ) -> list[FaixaHorario]:
        """Lista em ordem cronológica as faixas livres na sala e data informadas."""
        sala = self.obter_sala(sala_id)
        duracao_efetiva = (
            self._duracao_minima_minutos
            if duracao_minima_minutos is None
            else duracao_minima_minutos
        )
        if duracao_efetiva <= 0:
            raise ValueError("A duração mínima solicitada deve ser positiva.")

        duracao_minima = timedelta(minutes=duracao_efetiva)
        reservas_ativas = self.listar_reservas(
            sala_id=sala.identificador,
            data=data,
            apenas_ativas=True,
        )

        faixas_livres: list[FaixaHorario] = []
        cursor = sala.horario_abertura

        for reserva in reservas_ativas:
            if reserva.hora_inicio > cursor:
                self._adicionar_faixa_se_valida(
                    faixas_livres, data, cursor, reserva.hora_inicio, duracao_minima
                )
            cursor = max(cursor, reserva.hora_fim)

        if cursor < sala.horario_fechamento:
            self._adicionar_faixa_se_valida(
                faixas_livres, data, cursor, sala.horario_fechamento, duracao_minima
            )

        return faixas_livres

    def listar_reservas(
        self,
        sala_id: str | None = None,
        data: date | None = None,
        apenas_ativas: bool = True,
    ) -> list[Reserva]:
        """Retorna reservas ordenadas cronologicamente conforme os filtros."""
        sala_filtrada = self.obter_sala(sala_id).identificador if sala_id else None
        selecionadas = [
            reserva
            for reserva in self._reservas.values()
            if (sala_filtrada is None or reserva.sala_id == sala_filtrada)
            and (data is None or reserva.data == data)
            and (not apenas_ativas or reserva.ativa)
        ]
        selecionadas.sort(
            key=lambda r: (r.data, r.hora_inicio, r.hora_fim, r.identificador)
        )
        return selecionadas

    def _validar_solicitacao_reserva(
        self,
        sala: Sala,
        solicitacao: SolicitacaoReserva,
    ) -> None:
        """Valida horários, duração, capacidade e ausência de conflitos."""
        if solicitacao.hora_inicio >= solicitacao.hora_fim:
            raise ValueError("O horário de início deve ser anterior ao de término.")

        if not sala.dentro_do_funcionamento(
            solicitacao.hora_inicio, solicitacao.hora_fim
        ):
            raise HorarioFuncionamentoError(
                f"Horário fora do funcionamento da sala {sala.identificador} "
                f"({sala.horario_abertura.strftime('%H:%M')} - "
                f"{sala.horario_fechamento.strftime('%H:%M')})."
            )

        duracao = self._calcular_duracao(
            solicitacao.data, solicitacao.hora_inicio, solicitacao.hora_fim
        )
        if duracao < timedelta(minutes=self._duracao_minima_minutos):
            raise DuracaoReservaError(
                f"A duração mínima da reserva é de {self._duracao_minima_minutos} minutos."
            )
        if duracao > timedelta(minutes=self._duracao_maxima_minutos):
            raise DuracaoReservaError(
                f"A duração máxima da reserva é de {self._duracao_maxima_minutos} minutos."
            )

        if solicitacao.participantes is not None:
            if solicitacao.participantes <= 0:
                raise ValueError("O número de participantes deve ser positivo.")
            if not sala.comporta_participantes(solicitacao.participantes):
                raise CapacidadeExcedidaError(
                    f"Sala {sala.identificador} comporta no máximo "
                    f"{sala.capacidade} participantes."
                )

        reservas_ativas = self.listar_reservas(
            sala_id=sala.identificador,
            data=solicitacao.data,
            apenas_ativas=True,
        )
        for reserva_existente in reservas_ativas:
            if reserva_existente.sobrepoe(
                solicitacao.hora_inicio, solicitacao.hora_fim
            ):
                raise ConflitoHorarioError(
                    f"Conflito de horário com a reserva {reserva_existente.identificador} "
                    f"({reserva_existente.hora_inicio.strftime('%H:%M')} - "
                    f"{reserva_existente.hora_fim.strftime('%H:%M')})."
                )

    def _definir_identificador_reserva(self, identificador: str | None) -> str:
        """Valida identificador informado ou gera um novo sequencialmente."""
        if identificador is not None:
            identificador_limpo = self._normalizar_texto(
                identificador, "Identificador da reserva"
            )
            if identificador_limpo in self._reservas:
                raise ValueError(f"Reserva {identificador_limpo} já existe.")
            return identificador_limpo

        while True:
            self._sequencia_reservas += 1
            candidato = f"RES-{self._sequencia_reservas:04d}"
            if candidato not in self._reservas:
                return candidato

    def _calcular_penalidade_cancelamento(
        self, antecedencia: timedelta
    ) -> PenalidadeCancelamento:
        """Determina o nível de penalidade segundo a antecedência do cancelamento."""
        if antecedencia >= timedelta(hours=ANTECEDENCIA_SEM_PENALIDADE_HORAS):
            return PenalidadeCancelamento.SEM_PENALIDADE
        if antecedencia >= timedelta(hours=ANTECEDENCIA_PENALIDADE_PARCIAL_HORAS):
            return PenalidadeCancelamento.PARCIAL
        return PenalidadeCancelamento.INTEGRAL

    def _adicionar_faixa_se_valida(
        self,
        faixas: list[FaixaHorario],
        data: date,
        inicio: time,
        fim: time,
        duracao_minima: timedelta,
    ) -> None:
        """Adiciona uma faixa livre caso atenda à duração mínima solicitada."""
        if inicio < fim and self._calcular_duracao(data, inicio, fim) >= duracao_minima:
            faixas.append(FaixaHorario(inicio=inicio, fim=fim))

    def _calcular_duracao(self, data: date, inicio: time, fim: time) -> timedelta:
        """Calcula o intervalo exato entre dois horários em uma mesma data."""
        return datetime.combine(data, fim) - datetime.combine(data, inicio)

    def _normalizar_texto(self, valor: str, nome_campo: str) -> str:
        """Remove espaços extras e valida que o texto não é vazio."""
        texto = valor.strip()
        if not texto:
            raise ValueError(f"{nome_campo} é obrigatório.")
        return texto

    def _normalizar_recursos(self, recursos: Iterable[str]) -> tuple[str, ...]:
        """Padroniza e remove duplicidades dos recursos informados."""
        if isinstance(recursos, (str, bytes)):
            raise ValueError(
                "Os recursos devem ser informados como uma coleção de itens."
            )
        itens_limpos = (recurso.strip() for recurso in recursos)
        return tuple(dict.fromkeys(item for item in itens_limpos if item))
