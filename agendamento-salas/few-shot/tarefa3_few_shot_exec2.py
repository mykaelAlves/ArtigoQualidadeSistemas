"""Sistema de agendamento de salas e consultas."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum


DURACAO_MINIMA_PADRAO = timedelta(minutes=15)
DURACAO_MAXIMA_PADRAO = timedelta(hours=4)

ANTECEDENCIA_SEM_PENALIDADE = timedelta(hours=24)
ANTECEDENCIA_PENALIDADE_PARCIAL = timedelta(hours=2)
PERCENTUAL_PENALIDADE_PARCIAL = 0.50
PERCENTUAL_PENALIDADE_INTEGRAL = 1.00


class StatusReserva(Enum):
    """Estados possíveis de uma reserva no sistema."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class PenalidadeCancelamento(Enum):
    """Níveis de penalidade aplicáveis no cancelamento de uma reserva."""

    SEM_PENALIDADE = "sem_penalidade"
    PARCIAL = "parcial"
    INTEGRAL = "integral"


class ErroAgendamento(Exception):
    """Exceção base para erros de regra de negócio do sistema de agendamento."""


class SalaNaoEncontradaError(ErroAgendamento):
    """Lançada quando a sala informada não está cadastrada."""


class ReservaNaoEncontradaError(ErroAgendamento):
    """Lançada quando a reserva informada não existe."""


class ConflitoHorarioError(ErroAgendamento):
    """Lançada quando uma reserva sobrepõe outra reserva ativa."""


class CancelamentoInvalidoError(ErroAgendamento):
    """Lançada quando o cancelamento não é permitido para a reserva."""


@dataclass(frozen=True)
class Sala:
    """Representa uma sala ou consultório disponível para agendamento."""

    identificador: str
    nome: str
    capacidade: int
    horario_abertura: time
    horario_fechamento: time
    recursos: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        identificador_limpo = self.identificador.strip()
        nome_limpo = self.nome.strip()
        if not identificador_limpo or not nome_limpo:
            raise ValueError("Identificador e nome da sala são obrigatórios.")
        if isinstance(self.capacidade, bool) or self.capacidade <= 0:
            raise ValueError("A capacidade da sala deve ser positiva.")
        if (self.horario_abertura.tzinfo is None) != (
            self.horario_fechamento.tzinfo is None
        ):
            raise ValueError("Os horários da sala devem ter fuso horário consistente.")
        if self.horario_abertura >= self.horario_fechamento:
            raise ValueError("O horário de abertura deve ser anterior ao de fechamento.")
        if isinstance(self.recursos, str):
            raise TypeError("Os recursos devem ser informados em uma coleção de textos.")

        recursos_limpos = tuple(
            recurso.strip() for recurso in self.recursos if recurso.strip()
        )
        object.__setattr__(self, "identificador", identificador_limpo)
        object.__setattr__(self, "nome", nome_limpo)
        object.__setattr__(self, "recursos", recursos_limpos)


@dataclass(frozen=True)
class FaixaHorario:
    """Representa uma faixa contínua de horário disponível em uma data."""

    data: date
    hora_inicio: time
    hora_termino: time

    def __post_init__(self) -> None:
        if (self.hora_inicio.tzinfo is None) != (self.hora_termino.tzinfo is None):
            raise ValueError("Os horários da faixa devem ter fuso horário consistente.")
        if self.hora_inicio >= self.hora_termino:
            raise ValueError("O horário de início deve ser anterior ao de término.")

    @property
    def duracao(self) -> timedelta:
        """Calcula a duração total da faixa de horário."""
        inicio = datetime.combine(self.data, self.hora_inicio)
        termino = datetime.combine(self.data, self.hora_termino)
        return termino - inicio


@dataclass(frozen=True)
class SolicitacaoReserva:
    """Dados necessários para solicitar a criação de uma reserva."""

    sala_id: str
    solicitante: str
    data: date
    hora_inicio: time
    hora_termino: time
    participantes: int | None = None


@dataclass(frozen=True)
class RegistroCancelamento:
    """Registra os detalhes e a penalidade aplicados a um cancelamento."""

    momento: datetime
    antecedencia: timedelta
    penalidade: PenalidadeCancelamento
    percentual_penalidade: float


@dataclass(frozen=True)
class PoliticaCancelamento:
    """Define regras e faixas de antecedência para penalidade no cancelamento."""

    antecedencia_sem_penalidade: timedelta = ANTECEDENCIA_SEM_PENALIDADE
    antecedencia_parcial: timedelta = ANTECEDENCIA_PENALIDADE_PARCIAL
    percentual_parcial: float = PERCENTUAL_PENALIDADE_PARCIAL
    percentual_integral: float = PERCENTUAL_PENALIDADE_INTEGRAL
    bloquear_abaixo_minimo: bool = False

    def __post_init__(self) -> None:
        if self.antecedencia_parcial < timedelta(0):
            raise ValueError("A antecedência parcial não pode ser negativa.")
        if self.antecedencia_sem_penalidade < self.antecedencia_parcial:
            raise ValueError(
                "A antecedência sem penalidade deve ser maior ou igual à parcial."
            )
        if not 0.0 <= self.percentual_parcial <= 1.0:
            raise ValueError("O percentual de penalidade parcial deve estar entre 0 e 1.")
        if not 0.0 <= self.percentual_integral <= 1.0:
            raise ValueError("O percentual de penalidade integral deve estar entre 0 e 1.")
        if self.percentual_parcial > self.percentual_integral:
            raise ValueError(
                "A penalidade parcial não pode ser superior à penalidade integral."
            )

    def avaliar(
        self,
        inicio_reserva: datetime,
        termino_reserva: datetime,
        momento: datetime,
    ) -> RegistroCancelamento:
        """Avalia a elegibilidade e calcula a penalidade de um cancelamento."""
        if (momento.tzinfo is None) != (inicio_reserva.tzinfo is None):
            raise ValueError(
                "O momento de cancelamento deve ter fuso horário compatível com a reserva."
            )
        if momento >= termino_reserva:
            raise CancelamentoInvalidoError(
                "Não é possível cancelar uma reserva já encerrada."
            )
        if momento >= inicio_reserva:
            raise CancelamentoInvalidoError(
                "Não é possível cancelar uma reserva já iniciada."
            )

        antecedencia = inicio_reserva - momento
        if antecedencia >= self.antecedencia_sem_penalidade:
            return RegistroCancelamento(
                momento=momento,
                antecedencia=antecedencia,
                penalidade=PenalidadeCancelamento.SEM_PENALIDADE,
                percentual_penalidade=0.0,
            )
        if antecedencia >= self.antecedencia_parcial:
            return RegistroCancelamento(
                momento=momento,
                antecedencia=antecedencia,
                penalidade=PenalidadeCancelamento.PARCIAL,
                percentual_penalidade=self.percentual_parcial,
            )
        if self.bloquear_abaixo_minimo:
            raise CancelamentoInvalidoError(
                "Cancelamento bloqueado por antecedência inferior ao limite mínimo."
            )
        return RegistroCancelamento(
            momento=momento,
            antecedencia=antecedencia,
            penalidade=PenalidadeCancelamento.INTEGRAL,
            percentual_penalidade=self.percentual_integral,
        )


@dataclass
class Reserva:
    """Representa uma reserva de sala ou consulta agendada."""

    identificador: str
    sala_id: str
    solicitante: str
    data: date
    hora_inicio: time
    hora_termino: time
    participantes: int | None = None
    status: StatusReserva = StatusReserva.ATIVA
    cancelamento: RegistroCancelamento | None = None

    @property
    def ativa(self) -> bool:
        """Indica se a reserva permanece ativa."""
        return self.status == StatusReserva.ATIVA

    @property
    def inicio(self) -> datetime:
        """Retorna o instante completo de início da reserva."""
        return datetime.combine(self.data, self.hora_inicio)

    @property
    def termino(self) -> datetime:
        """Retorna o instante completo de término da reserva."""
        return datetime.combine(self.data, self.hora_termino)

    @property
    def duracao(self) -> timedelta:
        """Calcula a duração total da reserva."""
        return self.termino - self.inicio

    def sobrepoe(self, outro_inicio: datetime, outro_termino: datetime) -> bool:
        """Verifica se há sobreposição com outro intervalo de horário."""
        return self.inicio < outro_termino and outro_inicio < self.termino


class SistemaAgendamento:
    """Gerencia salas, reservas, conflitos, cancelamentos e disponibilidades."""

    def __init__(
        self,
        duracao_minima: timedelta = DURACAO_MINIMA_PADRAO,
        duracao_maxima: timedelta = DURACAO_MAXIMA_PADRAO,
        politica_cancelamento: PoliticaCancelamento | None = None,
    ) -> None:
        if duracao_minima <= timedelta(0):
            raise ValueError("A duração mínima da reserva deve ser positiva.")
        if duracao_maxima < duracao_minima:
            raise ValueError(
                "A duração máxima não pode ser menor que a duração mínima."
            )
        self._duracao_minima = duracao_minima
        self._duracao_maxima = duracao_maxima
        self._politica_cancelamento = politica_cancelamento or PoliticaCancelamento()
        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}
        self._sequencia_reservas = 0

    def cadastrar_sala(self, sala: Sala) -> Sala:
        """Cadastra uma nova sala ou consultório no sistema."""
        if sala.identificador in self._salas:
            raise ErroAgendamento(f"Sala {sala.identificador} já está cadastrada.")
        self._salas[sala.identificador] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Recupera uma sala cadastrada pelo identificador."""
        chave = sala_id.strip()
        sala = self._salas.get(chave)
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala {chave} não encontrada.")
        return sala

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Recupera uma reserva pelo identificador."""
        chave = reserva_id.strip()
        reserva = self._reservas.get(chave)
        if reserva is None:
            raise ReservaNaoEncontradaError(f"Reserva {chave} não encontrada.")
        return reserva

    def criar_reserva(self, solicitacao: SolicitacaoReserva) -> Reserva:
        """Valida regras de negócio, verifica conflitos e registra uma reserva."""
        sala = self.obter_sala(solicitacao.sala_id)
        solicitante_limpo = self._validar_solicitacao(solicitacao, sala)

        inicio = datetime.combine(solicitacao.data, solicitacao.hora_inicio)
        termino = datetime.combine(solicitacao.data, solicitacao.hora_termino)
        self._verificar_conflitos(sala.identificador, solicitacao.data, inicio, termino)

        self._sequencia_reservas += 1
        identificador = f"RES-{self._sequencia_reservas:04d}"
        reserva = Reserva(
            identificador=identificador,
            sala_id=sala.identificador,
            solicitante=solicitante_limpo,
            data=solicitacao.data,
            hora_inicio=solicitacao.hora_inicio,
            hora_termino=solicitacao.hora_termino,
            participantes=solicitacao.participantes,
        )
        self._reservas[identificador] = reserva
        return reserva

    def cancelar_reserva(self, reserva_id: str, momento: datetime) -> Reserva:
        """Cancela uma reserva ativa aplicando a política de antecedência."""
        reserva = self.obter_reserva(reserva_id)
        if not reserva.ativa:
            raise CancelamentoInvalidoError(
                f"A reserva {reserva.identificador} já foi cancelada."
            )

        registro = self._politica_cancelamento.avaliar(
            inicio_reserva=reserva.inicio,
            termino_reserva=reserva.termino,
            momento=momento,
        )
        reserva.status = StatusReserva.CANCELADA
        reserva.cancelamento = registro
        return reserva

    def listar_reservas(
        self,
        sala_id: str | None = None,
        data: date | None = None,
        apenas_ativas: bool = True,
    ) -> list[Reserva]:
        """Lista reservas em ordem cronológica aplicando filtros opcionais."""
        chave_sala: str | None = None
        if sala_id is not None:
            chave_sala = self.obter_sala(sala_id).identificador

        filtradas = [
            reserva
            for reserva in self._reservas.values()
            if (chave_sala is None or reserva.sala_id == chave_sala)
            and (data is None or reserva.data == data)
            and (not apenas_ativas or reserva.ativa)
        ]
        filtradas.sort(key=lambda r: (r.data, r.hora_inicio, r.hora_termino))
        return filtradas

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data: date,
        duracao_minima: timedelta | None = None,
    ) -> list[FaixaHorario]:
        """Lista em ordem cronológica as faixas livres na sala para a data informada."""
        sala = self.obter_sala(sala_id)
        duracao_exigida = (
            self._duracao_minima if duracao_minima is None else duracao_minima
        )
        if duracao_exigida <= timedelta(0):
            raise ValueError("A duração mínima solicitada deve ser positiva.")

        abertura = datetime.combine(data, sala.horario_abertura)
        fechamento = datetime.combine(data, sala.horario_fechamento)
        reservas_ativas = self.listar_reservas(
            sala_id=sala.identificador,
            data=data,
            apenas_ativas=True,
        )

        disponiveis: list[FaixaHorario] = []
        cursor = abertura
        for reserva in reservas_ativas:
            if reserva.inicio > cursor and reserva.inicio - cursor >= duracao_exigida:
                disponiveis.append(
                    FaixaHorario(
                        data=data,
                        hora_inicio=cursor.timetz(),
                        hora_termino=reserva.inicio.timetz(),
                    )
                )
            if reserva.termino > cursor:
                cursor = reserva.termino

        if fechamento > cursor and fechamento - cursor >= duracao_exigida:
            disponiveis.append(
                FaixaHorario(
                    data=data,
                    hora_inicio=cursor.timetz(),
                    hora_termino=fechamento.timetz(),
                )
            )
        return disponiveis

    def _validar_solicitacao(
        self,
        solicitacao: SolicitacaoReserva,
        sala: Sala,
    ) -> str:
        """Valida os dados da solicitação contra as restrições da sala e do sistema."""
        solicitante_limpo = solicitacao.solicitante.strip()
        if not solicitante_limpo:
            raise ValueError("O nome do solicitante é obrigatório.")

        if (solicitacao.hora_inicio.tzinfo is None) != (
            solicitacao.hora_termino.tzinfo is None
        ) or (solicitacao.hora_inicio.tzinfo is None) != (
            sala.horario_abertura.tzinfo is None
        ):
            raise ValueError("Os horários devem ter fuso horário consistente.")

        if solicitacao.hora_inicio >= solicitacao.hora_termino:
            raise ValueError("O horário de início deve ser anterior ao de término.")

        if (
            solicitacao.hora_inicio < sala.horario_abertura
            or solicitacao.hora_termino > sala.horario_fechamento
        ):
            raise ErroAgendamento(
                f"Horário fora do funcionamento da sala {sala.identificador}."
            )

        duracao = datetime.combine(
            solicitacao.data, solicitacao.hora_termino
        ) - datetime.combine(solicitacao.data, solicitacao.hora_inicio)
        if duracao < self._duracao_minima or duracao > self._duracao_maxima:
            raise ErroAgendamento(
                "A duração da reserva está fora dos limites permitidos."
            )

        if solicitacao.participantes is not None:
            if (
                isinstance(solicitacao.participantes, bool)
                or solicitacao.participantes <= 0
            ):
                raise ValueError("O número de participantes deve ser positivo.")
            if solicitacao.participantes > sala.capacidade:
                raise ErroAgendamento(
                    f"Número de participantes excede a capacidade da sala {sala.identificador}."
                )

        return solicitante_limpo

    def _verificar_conflitos(
        self,
        sala_id: str,
        data: date,
        inicio: datetime,
        termino: datetime,
    ) -> None:
        """Bloqueia reservas que sobreponham outras reservas ativas."""
        reservas_ativas = self.listar_reservas(
            sala_id=sala_id,
            data=data,
            apenas_ativas=True,
        )
        for reserva in reservas_ativas:
            if reserva.sobrepoe(inicio, termino):
                raise ConflitoHorarioError(
                    f"Conflito de horário com a reserva {reserva.identificador}."
                )
