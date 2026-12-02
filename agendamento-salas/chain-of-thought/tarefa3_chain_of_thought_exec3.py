from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
import uuid


# =============================================================================
# Exceções de Domínio
# =============================================================================


class AgendamentoError(Exception):
    """Exceção base para erros do sistema de agendamento."""


class ValidacaoError(AgendamentoError):
    """Lançada quando parâmetros ou invariantes de domínio são inválidos."""


class EntidadeJaExisteError(AgendamentoError):
    """Lançada ao tentar cadastrar uma entidade com identificador duplicado."""


class EntidadeNaoEncontradaError(AgendamentoError):
    """Lançada quando uma sala ou reserva solicitada não existe."""


class ConflitoHorarioError(AgendamentoError):
    """Lançada quando há sobreposição com outra reserva ativa na mesma sala e data."""


class CancelamentoNaoPermitidoError(AgendamentoError):
    """Lançada quando o cancelamento viola o estado da reserva ou a política vigente."""


# =============================================================================
# Funções Auxiliares de Validação
# =============================================================================


def _validar_texto_obrigatorio(valor: str, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"O campo '{campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro_positivo(valor: int, campo: str) -> int:
    if not isinstance(valor, int) or isinstance(valor, bool) or valor <= 0:
        raise ValidacaoError(f"O campo '{campo}' deve ser um inteiro positivo.")
    return valor


def _validar_data(valor: date, campo: str) -> date:
    if not isinstance(valor, date) or isinstance(valor, datetime):
        raise ValidacaoError(f"O campo '{campo}' deve ser um objeto datetime.date válido.")
    return valor


def _validar_hora(valor: time, campo: str) -> time:
    if not isinstance(valor, time) or valor.tzinfo is not None:
        raise ValidacaoError(
            f"O campo '{campo}' deve ser um objeto datetime.time sem fuso horário."
        )
    return valor


def _validar_datetime_naive(valor: datetime, campo: str) -> datetime:
    if not isinstance(valor, datetime) or valor.tzinfo is not None:
        raise ValidacaoError(
            f"O campo '{campo}' deve ser um objeto datetime sem fuso horário."
        )
    return valor


def _validar_timedelta(
    valor: timedelta, campo: str, *, permitir_zero: bool = False
) -> timedelta:
    if not isinstance(valor, timedelta):
        raise ValidacaoError(f"O campo '{campo}' deve ser um objeto datetime.timedelta.")
    if permitir_zero:
        if valor < timedelta(0):
            raise ValidacaoError(f"O campo '{campo}' não pode ser negativo.")
    elif valor <= timedelta(0):
        raise ValidacaoError(f"O campo '{campo}' deve ser maior que zero.")
    return valor


# =============================================================================
# Enumerações e Objetos de Valor
# =============================================================================


class StatusReserva(Enum):
    """Estados possíveis do ciclo de vida de uma reserva."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class NivelPenalidade(Enum):
    """Classificação da penalidade aplicada no cancelamento."""

    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


@dataclass(frozen=True)
class FaixaHorario:
    """Intervalo diário semiaberto [inicio, fim) sem fuso horário."""

    inicio: time
    fim: time

    def __post_init__(self) -> None:
        _validar_hora(self.inicio, "inicio")
        _validar_hora(self.fim, "fim")
        if self.inicio >= self.fim:
            raise ValidacaoError(
                "O horário de início deve ser estritamente anterior ao de término."
            )

    @property
    def duracao(self) -> timedelta:
        base = date.min
        return datetime.combine(base, self.fim) - datetime.combine(base, self.inicio)

    def contem(self, outra: FaixaHorario) -> bool:
        """Verifica se esta faixa engloba integralmente a outra faixa."""
        return self.inicio <= outra.inicio and outra.fim <= self.fim

    def sobrepoe(self, outra: FaixaHorario) -> bool:
        """Verifica se há sobreposição temporal; faixas adjacentes não conflitam."""
        return self.inicio < outra.fim and outra.inicio < self.fim


@dataclass(frozen=True)
class PoliticaCancelamento:
    """Política de cancelamento baseada na antecedência até o início da reserva."""

    antecedencia_sem_penalidade: timedelta = timedelta(hours=24)
    antecedencia_penalidade_parcial: timedelta = timedelta(hours=2)
    percentual_penalidade_parcial: Decimal = Decimal("0.50")
    percentual_penalidade_integral: Decimal = Decimal("1.00")
    bloquear_abaixo_antecedencia_minima: bool = False

    def __post_init__(self) -> None:
        _validar_timedelta(
            self.antecedencia_sem_penalidade,
            "antecedencia_sem_penalidade",
            permitir_zero=True,
        )
        _validar_timedelta(
            self.antecedencia_penalidade_parcial,
            "antecedencia_penalidade_parcial",
            permitir_zero=True,
        )
        if self.antecedencia_penalidade_parcial > self.antecedencia_sem_penalidade:
            raise ValidacaoError(
                "A antecedência de penalidade parcial não pode superar a de isenção."
            )
        for campo, percentual in (
            ("percentual_penalidade_parcial", self.percentual_penalidade_parcial),
            ("percentual_penalidade_integral", self.percentual_penalidade_integral),
        ):
            if (
                not isinstance(percentual, Decimal)
                or percentual.is_nan()
                or percentual.is_infinite()
                or not (Decimal("0") <= percentual <= Decimal("1"))
            ):
                raise ValidacaoError(
                    f"O campo '{campo}' deve ser um Decimal finito entre 0 e 1."
                )

    def avaliar(self, antecedencia: timedelta) -> tuple[NivelPenalidade, Decimal]:
        """Determina o nível e percentual de penalidade para a antecedência informada."""
        if antecedencia <= timedelta(0):
            raise CancelamentoNaoPermitidoError(
                "Não é possível cancelar uma reserva já iniciada ou encerrada."
            )
        if antecedencia >= self.antecedencia_sem_penalidade:
            return NivelPenalidade.SEM_PENALIDADE, Decimal("0.00")
        if antecedencia >= self.antecedencia_penalidade_parcial:
            return NivelPenalidade.PENALIDADE_PARCIAL, self.percentual_penalidade_parcial
        if self.bloquear_abaixo_antecedencia_minima:
            raise CancelamentoNaoPermitidoError(
                "Cancelamento bloqueado: antecedência inferior ao mínimo exigido pela política."
            )
        return NivelPenalidade.PENALIDADE_INTEGRAL, self.percentual_penalidade_integral


@dataclass(frozen=True)
class ReciboCancelamento:
    """Registro imutável com os detalhes do cancelamento efetuado."""

    reserva_id: str
    cancelado_em: datetime
    antecedencia: timedelta
    nivel_penalidade: NivelPenalidade
    percentual_penalidade: Decimal


# =============================================================================
# Entidades de Domínio
# =============================================================================


@dataclass(frozen=True)
class Sala:
    """Representa uma sala ou consultório disponível para agendamento."""

    id: str
    nome: str
    capacidade: int
    horario_funcionamento: FaixaHorario
    recursos: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _validar_texto_obrigatorio(self.id, "id"))
        object.__setattr__(self, "nome", _validar_texto_obrigatorio(self.nome, "nome"))
        _validar_inteiro_positivo(self.capacidade, "capacidade")
        if not isinstance(self.horario_funcionamento, FaixaHorario):
            raise ValidacaoError("horario_funcionamento deve ser uma FaixaHorario válida.")
        if not isinstance(self.recursos, (set, frozenset, list, tuple)):
            raise ValidacaoError("recursos deve ser uma coleção de strings.")
        recursos_normalizados = frozenset(
            _validar_texto_obrigatorio(item, "recursos") for item in self.recursos
        )
        object.__setattr__(self, "recursos", recursos_normalizados)

    def comporta_participantes(self, participantes: int) -> bool:
        return 1 <= participantes <= self.capacidade

    def esta_no_horario_funcionamento(self, faixa: FaixaHorario) -> bool:
        return self.horario_funcionamento.contem(faixa)

    def possui_recurso(self, recurso: str) -> bool:
        alvo = _validar_texto_obrigatorio(recurso, "recurso").casefold()
        return any(item.casefold() == alvo for item in self.recursos)


class Reserva:
    """Entidade que representa o agendamento de uma sala em uma data e faixa de horário."""

    def __init__(
        self,
        reserva_id: str,
        sala_id: str,
        solicitante: str,
        data_reserva: date,
        faixa_horario: FaixaHorario,
        participantes: int | None = None,
        criada_em: datetime | None = None,
    ) -> None:
        self._id = _validar_texto_obrigatorio(reserva_id, "reserva_id")
        self._sala_id = _validar_texto_obrigatorio(sala_id, "sala_id")
        self._solicitante = _validar_texto_obrigatorio(solicitante, "solicitante")
        self._data = _validar_data(data_reserva, "data_reserva")
        if not isinstance(faixa_horario, FaixaHorario):
            raise ValidacaoError("faixa_horario deve ser uma instância de FaixaHorario.")
        self._faixa_horario = faixa_horario
        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")
        self._participantes = participantes
        self._criada_em = (
            _validar_datetime_naive(criada_em, "criada_em")
            if criada_em is not None
            else datetime.now()
        )
        self._status = StatusReserva.ATIVA
        self._recibo_cancelamento: ReciboCancelamento | None = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def sala_id(self) -> str:
        return self._sala_id

    @property
    def solicitante(self) -> str:
        return self._solicitante

    @property
    def data(self) -> date:
        return self._data

    @property
    def faixa_horario(self) -> FaixaHorario:
        return self._faixa_horario

    @property
    def participantes(self) -> int | None:
        return self._participantes

    @property
    def criada_em(self) -> datetime:
        return self._criada_em

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def recibo_cancelamento(self) -> ReciboCancelamento | None:
        return self._recibo_cancelamento

    @property
    def ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    @property
    def inicio_dt(self) -> datetime:
        return datetime.combine(self._data, self._faixa_horario.inicio)

    @property
    def fim_dt(self) -> datetime:
        return datetime.combine(self._data, self._faixa_horario.fim)

    def conflita_com(
        self, sala_id: str, data_reserva: date, faixa: FaixaHorario
    ) -> bool:
        """Verifica se esta reserva ativa conflita com a sala, data e faixa informadas."""
        return (
            self.ativa
            and self._sala_id == sala_id
            and self._data == data_reserva
            and self._faixa_horario.sobrepoe(faixa)
        )

    def cancelar(
        self, solicitado_em: datetime, politica: PoliticaCancelamento
    ) -> ReciboCancelamento:
        """Cancela a reserva aplicando a política vigente e registra o recibo."""
        _validar_datetime_naive(solicitado_em, "solicitado_em")
        if not isinstance(politica, PoliticaCancelamento):
            raise ValidacaoError("politica deve ser uma instância de PoliticaCancelamento.")
        if self._status == StatusReserva.CANCELADA:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{self._id}' já foi cancelada anteriormente."
            )

        antecedencia = self.inicio_dt - solicitado_em
        nivel, percentual = politica.avaliar(antecedencia)

        recibo = ReciboCancelamento(
            reserva_id=self._id,
            cancelado_em=solicitado_em,
            antecedencia=antecedencia,
            nivel_penalidade=nivel,
            percentual_penalidade=percentual,
        )
        self._status = StatusReserva.CANCELADA
        self._recibo_cancelamento = recibo
        return recibo

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._id!r}, sala_id={self._sala_id!r}, "
            f"data={self._data.isoformat()}, "
            f"faixa={self._faixa_horario.inicio.strftime('%H:%M')}-"
            f"{self._faixa_horario.fim.strftime('%H:%M')}, "
            f"status={self._status.value!r})"
        )


# =============================================================================
# Serviço Coordenador de Agendamento
# =============================================================================


class SistemaAgendamento:
    """Gerencia cadastro de salas, reservas, conflitos, cancelamentos e disponibilidade."""

    def __init__(
        self,
        duracao_minima: timedelta = timedelta(minutes=15),
        duracao_maxima: timedelta | None = timedelta(hours=8),
        politica_cancelamento: PoliticaCancelamento | None = None,
    ) -> None:
        self._duracao_minima = _validar_timedelta(duracao_minima, "duracao_minima")
        if duracao_maxima is not None:
            _validar_timedelta(duracao_maxima, "duracao_maxima")
            if self._duracao_minima > duracao_maxima:
                raise ValidacaoError(
                    "duracao_minima não pode ser superior a duracao_maxima."
                )
        self._duracao_maxima = duracao_maxima

        if politica_cancelamento is None:
            self._politica_cancelamento = PoliticaCancelamento()
        elif isinstance(politica_cancelamento, PoliticaCancelamento):
            self._politica_cancelamento = politica_cancelamento
        else:
            raise ValidacaoError(
                "politica_cancelamento deve ser uma instância de PoliticaCancelamento."
            )

        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}
        self._indice_sala_data: dict[tuple[str, date], list[str]] = {}

    @property
    def duracao_minima(self) -> timedelta:
        return self._duracao_minima

    @property
    def duracao_maxima(self) -> timedelta | None:
        return self._duracao_maxima

    @property
    def politica_cancelamento(self) -> PoliticaCancelamento:
        return self._politica_cancelamento

    # -------------------------------------------------------------------------
    # Cadastro e Consulta de Salas
    # -------------------------------------------------------------------------

    def cadastrar_sala(
        self,
        sala_id: str,
        nome: str,
        capacidade: int,
        hora_abertura: time,
        hora_fechamento: time,
        recursos: Iterable[str] | None = None,
    ) -> Sala:
        id_normalizado = _validar_texto_obrigatorio(sala_id, "sala_id")
        if id_normalizado in self._salas:
            raise EntidadeJaExisteError(
                f"Já existe uma sala cadastrada com o identificador '{id_normalizado}'."
            )

        faixa_funcionamento = FaixaHorario(hora_abertura, hora_fechamento)
        recursos_set = (
            frozenset(_validar_texto_obrigatorio(r, "recursos") for r in recursos)
            if recursos is not None
            else frozenset()
        )

        sala = Sala(
            id=id_normalizado,
            nome=nome,
            capacidade=capacidade,
            horario_funcionamento=faixa_funcionamento,
            recursos=recursos_set,
        )
        self._salas[sala.id] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        id_normalizado = _validar_texto_obrigatorio(sala_id, "sala_id")
        sala = self._salas.get(id_normalizado)
        if sala is None:
            raise EntidadeNaoEncontradaError(
                f"Sala '{id_normalizado}' não encontrada."
            )
        return sala

    def listar_salas(self) -> list[Sala]:
        return sorted(self._salas.values(), key=lambda sala: sala.id)

    # -------------------------------------------------------------------------
    # Criação, Consulta e Cancelamento de Reservas
    # -------------------------------------------------------------------------

    def criar_reserva(
        self,
        sala_id: str,
        solicitante: str,
        data_reserva: date,
        hora_inicio: time,
        hora_fim: time,
        participantes: int | None = None,
        criado_em: datetime | None = None,
    ) -> Reserva:
        sala = self.obter_sala(sala_id)
        _validar_data(data_reserva, "data_reserva")
        faixa = FaixaHorario(hora_inicio, hora_fim)

        self._validar_regras_sala_e_duracao(sala, faixa, participantes)
        self._verificar_conflitos(sala.id, data_reserva, faixa)

        reserva = Reserva(
            reserva_id=str(uuid.uuid4()),
            sala_id=sala.id,
            solicitante=solicitante,
            data_reserva=data_reserva,
            faixa_horario=faixa,
            participantes=participantes,
            criada_em=criado_em,
        )
        self._reservas[reserva.id] = reserva
        self._indice_sala_data.setdefault((sala.id, data_reserva), []).append(reserva.id)
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        id_normalizado = _validar_texto_obrigatorio(reserva_id, "reserva_id")
        reserva = self._reservas.get(id_normalizado)
        if reserva is None:
            raise EntidadeNaoEncontradaError(
                f"Reserva '{id_normalizado}' não encontrada."
            )
        return reserva

    def listar_reservas(
        self,
        sala_id: str | None = None,
        data_reserva: date | None = None,
        apenas_ativas: bool = False,
    ) -> list[Reserva]:
        id_sala_normalizado: str | None = None
        if sala_id is not None:
            id_sala_normalizado = self.obter_sala(sala_id).id
        if data_reserva is not None:
            _validar_data(data_reserva, "data_reserva")

        if id_sala_normalizado is not None and data_reserva is not None:
            ids = self._indice_sala_data.get((id_sala_normalizado, data_reserva), [])
            candidatos = [self._reservas[rid] for rid in ids]
        else:
            candidatos = list(self._reservas.values())

        resultado = [
            reserva
            for reserva in candidatos
            if (id_sala_normalizado is None or reserva.sala_id == id_sala_normalizado)
            and (data_reserva is None or reserva.data == data_reserva)
            and (not apenas_ativas or reserva.ativa)
        ]
        resultado.sort(
            key=lambda r: (r.data, r.faixa_horario.inicio, r.faixa_horario.fim)
        )
        return resultado

    def cancelar_reserva(
        self, reserva_id: str, solicitado_em: datetime | None = None
    ) -> ReciboCancelamento:
        reserva = self.obter_reserva(reserva_id)
        momento = (
            datetime.now()
            if solicitado_em is None
            else _validar_datetime_naive(solicitado_em, "solicitado_em")
        )
        return reserva.cancelar(momento, self._politica_cancelamento)

    # -------------------------------------------------------------------------
    # Listagem de Horários Disponíveis
    # -------------------------------------------------------------------------

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data_reserva: date,
        duracao_minima: timedelta | None = None,
    ) -> list[FaixaHorario]:
        """Lista cronologicamente todas as faixas livres que atendem à duração mínima."""
        sala = self.obter_sala(sala_id)
        _validar_data(data_reserva, "data_reserva")
        min_duracao = (
            self._duracao_minima
            if duracao_minima is None
            else _validar_timedelta(duracao_minima, "duracao_minima")
        )

        reservas_ativas = self._obter_reservas_ativas_ordenadas(sala.id, data_reserva)
        abertura_dt = datetime.combine(data_reserva, sala.horario_funcionamento.inicio)
        fechamento_dt = datetime.combine(data_reserva, sala.horario_funcionamento.fim)

        faixas_livres: list[FaixaHorario] = []
        cursor = abertura_dt

        for reserva in reservas_ativas:
            inicio_reserva = reserva.inicio_dt
            fim_reserva = reserva.fim_dt
            if inicio_reserva > cursor and (inicio_reserva - cursor) >= min_duracao:
                faixas_livres.append(FaixaHorario(cursor.time(), inicio_reserva.time()))
            if fim_reserva > cursor:
                cursor = fim_reserva

        if fechamento_dt > cursor and (fechamento_dt - cursor) >= min_duracao:
            faixas_livres.append(FaixaHorario(cursor.time(), fechamento_dt.time()))

        return faixas_livres

    # -------------------------------------------------------------------------
    # Métodos Auxiliares Privados
    # -------------------------------------------------------------------------

    def _validar_regras_sala_e_duracao(
        self, sala: Sala, faixa: FaixaHorario, participantes: int | None
    ) -> None:
        if not sala.esta_no_horario_funcionamento(faixa):
            abertura = sala.horario_funcionamento.inicio.strftime("%H:%M")
            fechamento = sala.horario_funcionamento.fim.strftime("%H:%M")
            raise ValidacaoError(
                f"A faixa solicitada excede o horário de funcionamento da sala "
                f"'{sala.id}' ({abertura} às {fechamento})."
            )

        duracao = faixa.duracao
        if duracao < self._duracao_minima:
            raise ValidacaoError(
                f"A duração da reserva ({duracao}) é inferior ao mínimo permitido "
                f"({self._duracao_minima})."
            )
        if self._duracao_maxima is not None and duracao > self._duracao_maxima:
            raise ValidacaoError(
                f"A duração da reserva ({duracao}) excede o máximo permitido "
                f"({self._duracao_maxima})."
            )

        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")
            if not sala.comporta_participantes(participantes):
                raise ValidacaoError(
                    f"Número de participantes ({participantes}) excede a capacidade "
                    f"da sala '{sala.id}' ({sala.capacidade})."
                )

    def _obter_reservas_ativas_ordenadas(
        self, sala_id: str, data_reserva: date
    ) -> list[Reserva]:
        ids = self._indice_sala_data.get((sala_id, data_reserva), [])
        ativas = [self._reservas[rid] for rid in ids if self._reservas[rid].ativa]
        ativas.sort(key=lambda r: (r.faixa_horario.inicio, r.faixa_horario.fim))
        return ativas

    def _verificar_conflitos(
        self, sala_id: str, data_reserva: date, faixa: FaixaHorario
    ) -> None:
        for reserva in self._obter_reservas_ativas_ordenadas(sala_id, data_reserva):
            if reserva.conflita_com(sala_id, data_reserva, faixa):
                raise ConflitoHorarioError(
                    f"Conflito de horário na sala '{sala_id}' em {data_reserva.isoformat()} "
                    f"com a reserva '{reserva.id}' "
                    f"({reserva.faixa_horario.inicio.strftime('%H:%M')}-"
                    f"{reserva.faixa_horario.fim.strftime('%H:%M')})."
                )


# =============================================================================
# Demonstração e Verificação Funcional
# =============================================================================


if __name__ == "__main__":
    sistema = SistemaAgendamento(
        duracao_minima=timedelta(minutes=30),
        duracao_maxima=timedelta(hours=4),
    )

    # 1. Cadastro de sala e criação de reservas
    sala = sistema.cadastrar_sala(
        sala_id="CONS-01",
        nome="Consultório 01",
        capacidade=4,
        hora_abertura=time(8, 0),
        hora_fechamento=time(18, 0),
        recursos=["Maca", "Computador", "Ar-condicionado"],
    )
    assert sala.possui_recurso("maca")

    dia = date(2026, 12, 10)
    r1 = sistema.criar_reserva(
        "CONS-01", "Dra. Ana", dia, time(9, 0), time(10, 0), participantes=2
    )
    # Reserva imediatamente adjacente permitida
    r2 = sistema.criar_reserva(
        "CONS-01", "Dr. Bruno", dia, time(10, 0), time(11, 30), participantes=3
    )
    r3 = sistema.criar_reserva(
        "CONS-01", "Dra. Carla", dia, time(12, 0), time(13, 0)
    )

    # 2. Bloqueio automático de conflito
    try:
        sistema.criar_reserva("CONS-01", "Paciente X", dia, time(9, 30), time(10, 30))
        raise AssertionError("Deveria ter bloqueado a sobreposição de horários.")
    except ConflitoHorarioError:
        pass

    # 3. Listagem de horários disponíveis (intervalo 11:30-12:00 tem 30 min)
    livres_30m = sistema.listar_horarios_disponiveis(
        "CONS-01", dia, duracao_minima=timedelta(minutes=30)
    )
    assert livres_30m == [
        FaixaHorario(time(8, 0), time(9, 0)),
        FaixaHorario(time(11, 30), time(12, 0)),
        FaixaHorario(time(13, 0), time(18, 0)),
    ]

    livres_60m = sistema.listar_horarios_disponiveis(
        "CONS-01", dia, duracao_minima=timedelta(minutes=60)
    )
    assert livres_60m == [
        FaixaHorario(time(8, 0), time(9, 0)),
        FaixaHorario(time(13, 0), time(18, 0)),
    ]

    # 4. Política de cancelamento e liberação do horário
    recibo_isento = sistema.cancelar_reserva(
        r1.id, solicitado_em=datetime(2026, 12, 8, 8, 0)
    )
    assert recibo_isento.nivel_penalidade == NivelPenalidade.SEM_PENALIDADE
    assert recibo_isento.percentual_penalidade == Decimal("0.00")

    recibo_parcial = sistema.cancelar_reserva(
        r2.id, solicitado_em=datetime(2026, 12, 10, 5, 0)
    )
    assert recibo_parcial.nivel_penalidade == NivelPenalidade.PENALIDADE_PARCIAL
    assert recibo_parcial.percentual_penalidade == Decimal("0.50")

    # Impede cancelamento duplicado
    try:
        sistema.cancelar_reserva(r1.id, solicitado_em=datetime(2026, 12, 8, 9, 0))
        raise AssertionError("Deveria impedir novo cancelamento de reserva cancelada.")
    except CancelamentoNaoPermitidoError:
        pass

    # Impede cancelamento de reserva já iniciada
    try:
        sistema.cancelar_reserva(r3.id, solicitado_em=datetime(2026, 12, 10, 12, 0))
        raise AssertionError("Deveria impedir cancelamento após início da reserva.")
    except CancelamentoNaoPermitidoError:
        pass

    # Horário liberado após cancelamentos permite novo agendamento
    r4 = sistema.criar_reserva(
        "CONS-01", "Dr. Diego", dia, time(9, 0), time(11, 30), participantes=4
    )
    assert r4.ativa

    print("Todas as verificações do sistema de agendamento foram concluídas com sucesso.")
