"""Sistema de agendamento de salas e consultas."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum


DURACAO_MINIMA_PADRAO_MINUTOS = 30
DURACAO_MAXIMA_PADRAO_MINUTOS = 480
ANTECEDENCIA_SEM_PENALIDADE_HORAS = 24
ANTECEDENCIA_PENALIDADE_PARCIAL_HORAS = 2
PERCENTUAL_PENALIDADE_PARCIAL = 0.50
PERCENTUAL_PENALIDADE_INTEGRAL = 1.00


class StatusReserva(Enum):
    """Estados possíveis no ciclo de vida de uma reserva."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class NivelPenalidade(Enum):
    """Níveis de penalidade aplicáveis em cancelamentos de reservas."""

    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


class ErroAgendamento(Exception):
    """Exceção base para erros de regra de negócio do agendamento."""


class SalaJaCadastradaError(ErroAgendamento):
    """Lançada ao tentar cadastrar uma sala com identificador duplicado."""


class SalaNaoEncontradaError(ErroAgendamento):
    """Lançada quando a sala solicitada não está cadastrada."""


class ReservaNaoEncontradaError(ErroAgendamento):
    """Lançada quando a reserva solicitada não existe."""


class HorarioInvalidoError(ErroAgendamento):
    """Lançada quando a faixa de horário ou duração viola as regras."""


class CapacidadeExcedidaError(ErroAgendamento):
    """Lançada quando o número de participantes excede a capacidade da sala."""


class ConflitoHorarioError(ErroAgendamento):
    """Lançada quando há sobreposição com uma reserva ativa existente."""


class CancelamentoNaoPermitidoError(ErroAgendamento):
    """Lançada quando uma reserva não pode ser cancelada."""


def _calcular_duracao_minutos(
    data_referencia: date,
    inicio: time,
    fim: time,
) -> float:
    """Calcula a duração em minutos entre dois horários de uma mesma data."""
    inicio_dt = datetime.combine(data_referencia, inicio)
    fim_dt = datetime.combine(data_referencia, fim)
    return (fim_dt - inicio_dt).total_seconds() / 60.0


@dataclass(frozen=True)
class PoliticaCancelamento:
    """Regras de penalidade por antecedência para cancelamento de reservas."""

    horas_sem_penalidade: float = ANTECEDENCIA_SEM_PENALIDADE_HORAS
    horas_penalidade_parcial: float = ANTECEDENCIA_PENALIDADE_PARCIAL_HORAS
    percentual_parcial: float = PERCENTUAL_PENALIDADE_PARCIAL
    percentual_integral: float = PERCENTUAL_PENALIDADE_INTEGRAL

    def __post_init__(self) -> None:
        if self.horas_penalidade_parcial < 0:
            raise ValueError("As horas de antecedência não podem ser negativas.")
        if self.horas_sem_penalidade < self.horas_penalidade_parcial:
            raise ValueError(
                "A antecedência sem penalidade deve ser maior ou igual à parcial."
            )
        if not 0.0 <= self.percentual_parcial <= 1.0:
            raise ValueError("O percentual parcial deve estar entre 0.0 e 1.0.")
        if not 0.0 <= self.percentual_integral <= 1.0:
            raise ValueError("O percentual integral deve estar entre 0.0 e 1.0.")
        if self.percentual_integral < self.percentual_parcial:
            raise ValueError(
                "A penalidade integral deve ser maior ou igual à parcial."
            )

    def avaliar(self, antecedencia: timedelta) -> tuple[NivelPenalidade, float]:
        """Determina o nível e o percentual de penalidade pela antecedência."""
        if antecedencia >= timedelta(hours=self.horas_sem_penalidade):
            return NivelPenalidade.SEM_PENALIDADE, 0.0
        if antecedencia >= timedelta(hours=self.horas_penalidade_parcial):
            return NivelPenalidade.PENALIDADE_PARCIAL, self.percentual_parcial
        return NivelPenalidade.PENALIDADE_INTEGRAL, self.percentual_integral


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
        if not identificador_limpo:
            raise ValueError("O identificador da sala é obrigatório.")
        if not nome_limpo:
            raise ValueError("O nome da sala é obrigatório.")
        if self.capacidade <= 0:
            raise ValueError("A capacidade da sala deve ser positiva.")
        if (self.horario_abertura.tzinfo is None) != (
            self.horario_fechamento.tzinfo is None
        ):
            raise ValueError(
                "Abertura e fechamento devem usar o mesmo padrão de fuso horário."
            )
        if self.horario_abertura >= self.horario_fechamento:
            raise ValueError(
                "O horário de abertura deve ser anterior ao de fechamento."
            )
        if isinstance(self.recursos, str):
            raise TypeError("Os recursos devem ser informados como coleção de textos.")

        recursos_limpos = tuple(
            dict.fromkeys(item.strip() for item in self.recursos if item.strip())
        )
        object.__setattr__(self, "identificador", identificador_limpo)
        object.__setattr__(self, "nome", nome_limpo)
        object.__setattr__(self, "recursos", recursos_limpos)

    def comporta_horario(self, inicio: time, fim: time) -> bool:
        """Verifica se a faixa solicitada respeita o funcionamento da sala."""
        return inicio >= self.horario_abertura and fim <= self.horario_fechamento


@dataclass(frozen=True)
class FaixaHorario:
    """Representa um intervalo contínuo de disponibilidade em um dia."""

    inicio: time
    fim: time

    def __post_init__(self) -> None:
        if (self.inicio.tzinfo is None) != (self.fim.tzinfo is None):
            raise ValueError("Início e fim devem usar o mesmo padrão de fuso horário.")
        if self.inicio >= self.fim:
            raise HorarioInvalidoError(
                "O horário de início deve ser anterior ao de término."
            )

    @property
    def duracao_minutos(self) -> float:
        """Calcula a duração da faixa de horário em minutos."""
        return _calcular_duracao_minutos(date.min, self.inicio, self.fim)


@dataclass(frozen=True)
class SolicitacaoReserva:
    """Dados necessários para solicitar o agendamento de uma reserva."""

    sala_id: str
    solicitante: str
    data: date
    inicio: time
    fim: time
    participantes: int | None = None


@dataclass
class Reserva:
    """Representa uma reserva de sala ou consulta agendada."""

    identificador: str
    sala_id: str
    solicitante: str
    data: date
    inicio: time
    fim: time
    participantes: int | None = None
    status: StatusReserva = StatusReserva.ATIVA
    cancelada_em: datetime | None = None
    nivel_penalidade: NivelPenalidade | None = None
    percentual_penalidade: float = 0.0

    @property
    def ativa(self) -> bool:
        """Indica se a reserva está ativa."""
        return self.status == StatusReserva.ATIVA

    @property
    def inicio_datetime(self) -> datetime:
        """Retorna a data e hora completas do início da reserva."""
        return datetime.combine(self.data, self.inicio)

    @property
    def fim_datetime(self) -> datetime:
        """Retorna a data e hora completas do término da reserva."""
        return datetime.combine(self.data, self.fim)

    @property
    def duracao_minutos(self) -> float:
        """Calcula a duração total da reserva em minutos."""
        return _calcular_duracao_minutos(self.data, self.inicio, self.fim)

    def conflita_com(
        self,
        sala_id: str,
        data_consulta: date,
        inicio: time,
        fim: time,
    ) -> bool:
        """Verifica se a reserva ativa sobrepõe a faixa na mesma sala e data."""
        if not self.ativa or self.sala_id != sala_id or self.data != data_consulta:
            return False
        return self.inicio < fim and inicio < self.fim


class SistemaAgendamento:
    """Gerencia salas, reservas, conflitos, cancelamentos e disponibilidade."""

    def __init__(
        self,
        duracao_minima_minutos: int = DURACAO_MINIMA_PADRAO_MINUTOS,
        duracao_maxima_minutos: int = DURACAO_MAXIMA_PADRAO_MINUTOS,
        politica_cancelamento: PoliticaCancelamento | None = None,
    ) -> None:
        if duracao_minima_minutos <= 0:
            raise ValueError("A duração mínima deve ser positiva.")
        if duracao_maxima_minutos < duracao_minima_minutos:
            raise ValueError(
                "A duração máxima deve ser maior ou igual à duração mínima."
            )
        self._duracao_minima_minutos = duracao_minima_minutos
        self._duracao_maxima_minutos = duracao_maxima_minutos
        self._politica_cancelamento = politica_cancelamento or PoliticaCancelamento()
        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}
        self._sequencia_reservas = 0

    def cadastrar_sala(self, sala: Sala) -> Sala:
        """Cadastra uma nova sala ou consultório no sistema."""
        if sala.identificador in self._salas:
            raise SalaJaCadastradaError(
                f"Sala {sala.identificador} já está cadastrada."
            )
        self._salas[sala.identificador] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Retorna uma sala pelo identificador ou lança SalaNaoEncontradaError."""
        sala = self._salas.get(sala_id.strip())
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala {sala_id} não encontrada.")
        return sala

    def criar_reserva(self, solicitacao: SolicitacaoReserva) -> Reserva:
        """Valida regras de negócio, verifica conflitos e registra uma reserva."""
        sala = self.obter_sala(solicitacao.sala_id)
        solicitante_limpo = self._validar_solicitante(solicitacao.solicitante)
        self._validar_participantes(solicitacao.participantes, sala.capacidade)
        self._validar_horario_reserva(sala, solicitacao)
        self._validar_conflitos(
            sala.identificador,
            solicitacao.data,
            solicitacao.inicio,
            solicitacao.fim,
        )

        self._sequencia_reservas += 1
        reserva = Reserva(
            identificador=f"RES-{self._sequencia_reservas:04d}",
            sala_id=sala.identificador,
            solicitante=solicitante_limpo,
            data=solicitacao.data,
            inicio=solicitacao.inicio,
            fim=solicitacao.fim,
            participantes=solicitacao.participantes,
        )
        self._reservas[reserva.identificador] = reserva
        return reserva

    def cancelar_reserva(
        self,
        reserva_id: str,
        momento_cancelamento: datetime,
    ) -> Reserva:
        """Cancela uma reserva ativa aplicando a política de antecedência."""
        reserva = self.obter_reserva(reserva_id)
        self._validar_cancelamento(reserva, momento_cancelamento)

        antecedencia = reserva.inicio_datetime - momento_cancelamento
        nivel, percentual = self._politica_cancelamento.avaliar(antecedencia)

        reserva.status = StatusReserva.CANCELADA
        reserva.cancelada_em = momento_cancelamento
        reserva.nivel_penalidade = nivel
        reserva.percentual_penalidade = percentual
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Retorna uma reserva pelo identificador ou lança ReservaNaoEncontradaError."""
        reserva = self._reservas.get(reserva_id.strip())
        if reserva is None:
            raise ReservaNaoEncontradaError(f"Reserva {reserva_id} não encontrada.")
        return reserva

    def listar_reservas(
        self,
        sala_id: str | None = None,
        data_consulta: date | None = None,
        apenas_ativas: bool = False,
    ) -> list[Reserva]:
        """Lista reservas filtradas opcionalmente por sala, data e status ativo."""
        sala_filtro: str | None = None
        if sala_id is not None:
            sala_filtro = self.obter_sala(sala_id).identificador

        filtradas = [
            reserva
            for reserva in self._reservas.values()
            if (sala_filtro is None or reserva.sala_id == sala_filtro)
            and (data_consulta is None or reserva.data == data_consulta)
            and (not apenas_ativas or reserva.ativa)
        ]
        filtradas.sort(key=lambda item: (item.data, item.inicio, item.fim))
        return filtradas

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data_consulta: date,
        duracao_minima_minutos: int | None = None,
    ) -> list[FaixaHorario]:
        """Lista em ordem cronológica todas as faixas livres de uma sala na data."""
        sala = self.obter_sala(sala_id)
        duracao_minima = (
            self._duracao_minima_minutos
            if duracao_minima_minutos is None
            else duracao_minima_minutos
        )
        if duracao_minima <= 0:
            raise ValueError("A duração mínima solicitada deve ser positiva.")

        reservas_ativas = self.listar_reservas(
            sala_id=sala.identificador,
            data_consulta=data_consulta,
            apenas_ativas=True,
        )

        faixas_livres: list[FaixaHorario] = []
        cursor = sala.horario_abertura

        for reserva in reservas_ativas:
            if reserva.inicio > cursor:
                self._adicionar_faixa_se_valida(
                    faixas_livres,
                    data_consulta,
                    cursor,
                    reserva.inicio,
                    duracao_minima,
                )
            if reserva.fim > cursor:
                cursor = reserva.fim

        if cursor < sala.horario_fechamento:
            self._adicionar_faixa_se_valida(
                faixas_livres,
                data_consulta,
                cursor,
                sala.horario_fechamento,
                duracao_minima,
            )

        return faixas_livres

    def _validar_solicitante(self, solicitante: str) -> str:
        """Garante que o nome do solicitante foi preenchido."""
        solicitante_limpo = solicitante.strip()
        if not solicitante_limpo:
            raise ValueError("O nome do solicitante é obrigatório.")
        return solicitante_limpo

    def _validar_participantes(
        self,
        participantes: int | None,
        capacidade: int,
    ) -> None:
        """Valida a quantidade opcional de participantes frente à capacidade da sala."""
        if participantes is None:
            return
        if participantes <= 0:
            raise ValueError("O número de participantes deve ser positivo.")
        if participantes > capacidade:
            raise CapacidadeExcedidaError(
                f"Número de participantes ({participantes}) excede a capacidade ({capacidade})."
            )

    def _validar_horario_reserva(
        self,
        sala: Sala,
        solicitacao: SolicitacaoReserva,
    ) -> None:
        """Valida consistência, funcionamento da sala e limites de duração."""
        inicio = solicitacao.inicio
        fim = solicitacao.fim

        if (inicio.tzinfo is None) != (fim.tzinfo is None):
            raise HorarioInvalidoError(
                "Os horários de início e término devem usar o mesmo fuso horário."
            )
        if (inicio.tzinfo is None) != (sala.horario_abertura.tzinfo is None):
            raise HorarioInvalidoError(
                "Os horários da reserva devem usar o mesmo fuso horário da sala."
            )
        if inicio >= fim:
            raise HorarioInvalidoError(
                "O horário de início deve ser anterior ao horário de término."
            )
        if not sala.comporta_horario(inicio, fim):
            raise HorarioInvalidoError(
                "O horário solicitado está fora do funcionamento da sala."
            )

        duracao = _calcular_duracao_minutos(solicitacao.data, inicio, fim)
        if duracao < self._duracao_minima_minutos:
            raise HorarioInvalidoError(
                f"A duração mínima permitida é de {self._duracao_minima_minutos} minutos."
            )
        if duracao > self._duracao_maxima_minutos:
            raise HorarioInvalidoError(
                f"A duração máxima permitida é de {self._duracao_maxima_minutos} minutos."
            )

    def _validar_conflitos(
        self,
        sala_id: str,
        data_consulta: date,
        inicio: time,
        fim: time,
    ) -> None:
        """Bloqueia reservas que sobreponham outras reservas ativas."""
        for reserva in self._reservas.values():
            if reserva.conflita_com(sala_id, data_consulta, inicio, fim):
                raise ConflitoHorarioError(
                    f"Conflito de horário com a reserva {reserva.identificador} "
                    f"({reserva.inicio.strftime('%H:%M')}-{reserva.fim.strftime('%H:%M')})."
                )

    def _validar_cancelamento(
        self,
        reserva: Reserva,
        momento_cancelamento: datetime,
    ) -> None:
        """Garante que a reserva esteja ativa e ainda não tenha iniciado ou encerrado."""
        if not reserva.ativa:
            raise CancelamentoNaoPermitidoError(
                f"A reserva {reserva.identificador} já foi cancelada."
            )
        if (momento_cancelamento.tzinfo is None) != (
            reserva.inicio_datetime.tzinfo is None
        ):
            raise ValueError(
                "O momento do cancelamento deve usar o mesmo fuso horário da reserva."
            )
        if momento_cancelamento >= reserva.fim_datetime:
            raise CancelamentoNaoPermitidoError(
                "Não é possível cancelar uma reserva já encerrada."
            )
        if momento_cancelamento >= reserva.inicio_datetime:
            raise CancelamentoNaoPermitidoError(
                "Não é possível cancelar uma reserva já iniciada."
            )

    def _adicionar_faixa_se_valida(
        self,
        faixas: list[FaixaHorario],
        data_consulta: date,
        inicio: time,
        fim: time,
        duracao_minima: int,
    ) -> None:
        """Adiciona uma faixa livre à lista se atender à duração mínima."""
        if _calcular_duracao_minutos(data_consulta, inicio, fim) >= duracao_minima:
            faixas.append(FaixaHorario(inicio=inicio, fim=fim))
