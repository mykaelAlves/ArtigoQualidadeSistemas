from __future__ import annotations

from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Iterable, Optional, Sequence
import uuid


# =============================================================================
# Exceções de Domínio
# =============================================================================


class AgendamentoError(Exception):
    """Exceção base para erros do sistema de agendamento."""


class DadosInvalidosError(AgendamentoError, ValueError):
    """Lançada quando os parâmetros informados são inválidos."""


class EntidadeNaoEncontradaError(AgendamentoError, LookupError):
    """Lançada quando uma entidade solicitada não existe no sistema."""


class SalaNaoEncontradaError(EntidadeNaoEncontradaError):
    """Lançada quando a sala informada não está cadastrada."""


class ReservaNaoEncontradaError(EntidadeNaoEncontradaError):
    """Lançada quando a reserva informada não está cadastrada."""


class SalaJaCadastradaError(AgendamentoError):
    """Lançada ao tentar cadastrar uma sala com identificador duplicado."""


class ForaDoHorarioFuncionamentoError(DadosInvalidosError):
    """Lançada quando a reserva extrapola o horário de funcionamento da sala."""


class DuracaoInvalidaError(DadosInvalidosError):
    """Lançada quando a duração da reserva viola os limites permitidos."""


class CapacidadeExcedidaError(DadosInvalidosError):
    """Lançada quando o número de participantes excede a capacidade da sala."""


class ConflitoHorarioError(AgendamentoError):
    """Lançada quando a reserva sobrepõe outra reserva ativa na mesma sala e data."""

    def __init__(self, mensagem: str, conflitos: tuple[Reserva, ...] = ()) -> None:
        super().__init__(mensagem)
        self.conflitos: tuple[Reserva, ...] = conflitos


class CancelamentoNaoPermitidoError(AgendamentoError):
    """Exceção base para impedimentos de cancelamento de reserva."""


class ReservaJaCanceladaError(CancelamentoNaoPermitidoError):
    """Lançada ao tentar cancelar uma reserva que já está cancelada."""


class ReservaJaIniciadaError(CancelamentoNaoPermitidoError):
    """Lançada ao tentar cancelar uma reserva já iniciada ou encerrada."""


class CancelamentoBloqueadoPorPoliticaError(CancelamentoNaoPermitidoError):
    """Lançada quando a política de cancelamento bloqueia o cancelamento."""


# =============================================================================
# Funções Auxiliares de Validação
# =============================================================================


def _validar_texto(valor: object, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise DadosInvalidosError(f"O campo '{campo}' deve ser um texto não vazio.")
    return valor.strip()


def _validar_inteiro_positivo(valor: object, campo: str) -> int:
    if not isinstance(valor, int) or isinstance(valor, bool) or valor < 1:
        raise DadosInvalidosError(
            f"O campo '{campo}' deve ser um inteiro maior ou igual a 1."
        )
    return valor


def _validar_data(valor: object, campo: str = "data") -> date:
    if not isinstance(valor, date) or isinstance(valor, datetime):
        raise DadosInvalidosError(
            f"O campo '{campo}' deve ser uma instância de datetime.date."
        )
    return valor


def _validar_time_naive(valor: object, campo: str) -> time:
    if not isinstance(valor, time):
        raise DadosInvalidosError(
            f"O campo '{campo}' deve ser uma instância de datetime.time."
        )
    if valor.tzinfo is not None:
        raise DadosInvalidosError(
            f"O campo '{campo}' não deve possuir fuso horário (tzinfo)."
        )
    return valor


def _validar_datetime_naive(valor: object, campo: str) -> datetime:
    if not isinstance(valor, datetime):
        raise DadosInvalidosError(
            f"O campo '{campo}' deve ser uma instância de datetime.datetime."
        )
    if valor.tzinfo is not None:
        raise DadosInvalidosError(
            f"O campo '{campo}' não deve possuir fuso horário (tzinfo)."
        )
    return valor


def _validar_timedelta_positivo(valor: object, campo: str) -> timedelta:
    if not isinstance(valor, timedelta) or valor <= timedelta(0):
        raise DadosInvalidosError(
            f"O campo '{campo}' deve ser um datetime.timedelta positivo."
        )
    return valor


# =============================================================================
# Enumerações e Objetos de Valor
# =============================================================================


class StatusReserva(str, Enum):
    """Estados possíveis no ciclo de vida de uma reserva."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class NivelPenalidade(str, Enum):
    """Níveis de penalidade aplicáveis no cancelamento de reservas."""

    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


@dataclass(frozen=True, order=True)
class FaixaHorario:
    """Representa uma faixa de horário contínua [inicio, fim) dentro de um dia."""

    inicio: time
    fim: time

    def __post_init__(self) -> None:
        inicio = _validar_time_naive(self.inicio, "inicio")
        fim = _validar_time_naive(self.fim, "fim")
        if inicio >= fim:
            raise DadosInvalidosError(
                "O horário de início deve ser estritamente anterior ao horário de término."
            )
        object.__setattr__(self, "inicio", inicio)
        object.__setattr__(self, "fim", fim)

    @property
    def duracao(self) -> timedelta:
        """Retorna a duração total da faixa horária."""
        return datetime.combine(date.min, self.fim) - datetime.combine(
            date.min, self.inicio
        )

    def sobrepoe(self, outra: FaixaHorario) -> bool:
        """Verifica se há sobreposição total ou parcial (faixas adjacentes retornam False)."""
        return self.inicio < outra.fim and outra.inicio < self.fim

    def contem(self, outra: FaixaHorario) -> bool:
        """Verifica se esta faixa contém integralmente a outra faixa."""
        return self.inicio <= outra.inicio and outra.fim <= self.fim

    def __str__(self) -> str:
        return f"{self.inicio.strftime('%H:%M')} - {self.fim.strftime('%H:%M')}"


@dataclass(frozen=True)
class RegraCancelamento:
    """Regra associada a uma faixa mínima de antecedência para cancelamento."""

    antecedencia_minima: timedelta
    nivel: NivelPenalidade
    percentual_penalidade: float
    permitido: bool = True
    descricao: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.antecedencia_minima, timedelta) or self.antecedencia_minima < timedelta(0):
            raise DadosInvalidosError(
                "A antecedência mínima da regra deve ser um timedelta não negativo."
            )
        if not isinstance(self.nivel, NivelPenalidade):
            raise DadosInvalidosError("Nível de penalidade inválido.")
        if (
            not isinstance(self.percentual_penalidade, (int, float))
            or isinstance(self.percentual_penalidade, bool)
            or not (0.0 <= float(self.percentual_penalidade) <= 100.0)
        ):
            raise DadosInvalidosError(
                "O percentual de penalidade deve estar entre 0 e 100."
            )
        if not isinstance(self.permitido, bool):
            raise DadosInvalidosError("O campo 'permitido' deve ser booleano.")
        if not isinstance(self.descricao, str):
            raise DadosInvalidosError("O campo 'descricao' deve ser um texto.")
        object.__setattr__(self, "percentual_penalidade", float(self.percentual_penalidade))


@dataclass(frozen=True)
class ResultadoCancelamento:
    """Registro do resultado obtido ao aplicar a política de cancelamento."""

    reserva_id: str
    cancelado_em: datetime
    antecedencia: timedelta
    nivel_penalidade: NivelPenalidade
    percentual_penalidade: float
    descricao: str


# =============================================================================
# Entidades de Domínio
# =============================================================================


@dataclass(frozen=True)
class Sala:
    """Modela uma sala ou consultório disponível para agendamento."""

    identificador: str
    nome: str
    capacidade: int
    horario_abertura: time
    horario_fechamento: time
    recursos: frozenset[str] = field(default_factory=frozenset)
    duracao_minima: Optional[timedelta] = None
    duracao_maxima: Optional[timedelta] = None

    def __post_init__(self) -> None:
        identificador = _validar_texto(self.identificador, "identificador")
        nome = _validar_texto(self.nome, "nome")
        capacidade = _validar_inteiro_positivo(self.capacidade, "capacidade")
        abertura = _validar_time_naive(self.horario_abertura, "horario_abertura")
        fechamento = _validar_time_naive(self.horario_fechamento, "horario_fechamento")

        if abertura >= fechamento:
            raise DadosInvalidosError(
                "O horário de abertura deve ser anterior ao horário de fechamento."
            )

        if isinstance(self.recursos, (str, bytes)):
            raise DadosInvalidosError(
                "Os recursos devem ser informados como coleção de textos, não como string única."
            )
        try:
            recursos_iter = iter(self.recursos)
        except TypeError as exc:
            raise DadosInvalidosError("O campo 'recursos' deve ser iterável.") from exc

        recursos_normalizados = frozenset(
            _validar_texto(recurso, "recurso") for recurso in recursos_iter
        )

        dur_min = (
            _validar_timedelta_positivo(self.duracao_minima, "duracao_minima")
            if self.duracao_minima is not None
            else None
        )
        dur_max = (
            _validar_timedelta_positivo(self.duracao_maxima, "duracao_maxima")
            if self.duracao_maxima is not None
            else None
        )

        if dur_min is not None and dur_max is not None and dur_max < dur_min:
            raise DuracaoInvalidaError(
                "A duração máxima da sala não pode ser inferior à duração mínima."
            )

        funcionamento = FaixaHorario(abertura, fechamento)
        if dur_min is not None and dur_min > funcionamento.duracao:
            raise DuracaoInvalidaError(
                "A duração mínima da sala excede o período diário de funcionamento."
            )

        object.__setattr__(self, "identificador", identificador)
        object.__setattr__(self, "nome", nome)
        object.__setattr__(self, "capacidade", capacidade)
        object.__setattr__(self, "horario_abertura", abertura)
        object.__setattr__(self, "horario_fechamento", fechamento)
        object.__setattr__(self, "recursos", recursos_normalizados)
        object.__setattr__(self, "duracao_minima", dur_min)
        object.__setattr__(self, "duracao_maxima", dur_max)

    @property
    def horario_funcionamento(self) -> FaixaHorario:
        """Retorna a faixa diária de funcionamento da sala."""
        return FaixaHorario(self.horario_abertura, self.horario_fechamento)

    def possui_recurso(self, recurso: str) -> bool:
        """Verifica se a sala possui o recurso especificado (comparação sem distinção de caixa)."""
        alvo = _validar_texto(recurso, "recurso").casefold()
        return any(item.casefold() == alvo for item in self.recursos)


class Reserva:
    """Representa uma reserva de sala/consultório em uma data e faixa de horário."""

    def __init__(
        self,
        identificador: str,
        sala_id: str,
        solicitante: str,
        data: date,
        faixa: FaixaHorario,
        participantes: Optional[int] = None,
        criada_em: Optional[datetime] = None,
    ) -> None:
        self._identificador: str = _validar_texto(identificador, "identificador")
        self._sala_id: str = _validar_texto(sala_id, "sala_id")
        self._solicitante: str = _validar_texto(solicitante, "solicitante")
        self._data: date = _validar_data(data, "data")
        if not isinstance(faixa, FaixaHorario):
            raise DadosInvalidosError(
                "O campo 'faixa' deve ser uma instância de FaixaHorario."
            )
        self._faixa: FaixaHorario = faixa
        self._participantes: Optional[int] = (
            _validar_inteiro_positivo(participantes, "participantes")
            if participantes is not None
            else None
        )
        self._criada_em: datetime = (
            _validar_datetime_naive(criada_em, "criada_em")
            if criada_em is not None
            else datetime.now()
        )
        self._status: StatusReserva = StatusReserva.ATIVA
        self._resultado_cancelamento: Optional[ResultadoCancelamento] = None

    @property
    def identificador(self) -> str:
        return self._identificador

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
    def faixa(self) -> FaixaHorario:
        return self._faixa

    @property
    def hora_inicio(self) -> time:
        return self._faixa.inicio

    @property
    def hora_fim(self) -> time:
        return self._faixa.fim

    @property
    def duracao(self) -> timedelta:
        return self._faixa.duracao

    @property
    def participantes(self) -> Optional[int]:
        return self._participantes

    @property
    def criada_em(self) -> datetime:
        return self._criada_em

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def resultado_cancelamento(self) -> Optional[ResultadoCancelamento]:
        return self._resultado_cancelamento

    @property
    def inicio_completo(self) -> datetime:
        """Combina data e hora de início em um datetime."""
        return datetime.combine(self._data, self._faixa.inicio)

    @property
    def fim_completo(self) -> datetime:
        """Combina data e hora de término em um datetime."""
        return datetime.combine(self._data, self._faixa.fim)

    @property
    def esta_ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    def conflita_com(self, sala_id: str, data: date, faixa: FaixaHorario) -> bool:
        """Indica se esta reserva ativa conflita com a sala, data e faixa fornecidas."""
        return (
            self.esta_ativa
            and self._sala_id == sala_id
            and self._data == data
            and self._faixa.sobrepoe(faixa)
        )

    def registrar_cancelamento(self, resultado: ResultadoCancelamento) -> None:
        """Transiciona a reserva para cancelada registrando o resultado da política."""
        if self._status == StatusReserva.CANCELADA:
            raise ReservaJaCanceladaError(
                f"A reserva '{self._identificador}' já foi cancelada."
            )
        if resultado.reserva_id != self._identificador:
            raise DadosInvalidosError(
                "O resultado de cancelamento informado não corresponde à reserva."
            )
        self._status = StatusReserva.CANCELADA
        self._resultado_cancelamento = resultado

    def __repr__(self) -> str:
        return (
            f"Reserva(identificador={self._identificador!r}, sala_id={self._sala_id!r}, "
            f"solicitante={self._solicitante!r}, data={self._data!r}, "
            f"faixa={str(self._faixa)!r}, participantes={self._participantes!r}, "
            f"status={self._status.value!r})"
        )


# =============================================================================
# Política de Cancelamento
# =============================================================================


class PoliticaCancelamento(ABC):
    """Abstração para políticas de avaliação de cancelamento de reservas."""

    @abstractmethod
    def avaliar(
        self, reserva: Reserva, momento_cancelamento: datetime
    ) -> ResultadoCancelamento:
        """Avalia o cancelamento da reserva no momento informado."""


class PoliticaCancelamentoPorAntecedencia(PoliticaCancelamento):
    """Política escalonada conforme a antecedência até o início da reserva."""

    def __init__(
        self,
        regras: Optional[Sequence[RegraCancelamento]] = None,
        *,
        bloquear_abaixo_de_2h: bool = False,
    ) -> None:
        if regras is not None and bloquear_abaixo_de_2h:
            raise DadosInvalidosError(
                "Não combine 'regras' personalizadas com 'bloquear_abaixo_de_2h'."
            )

        if regras is None:
            regras_selecionadas: Sequence[RegraCancelamento] = (
                RegraCancelamento(
                    antecedencia_minima=timedelta(hours=24),
                    nivel=NivelPenalidade.SEM_PENALIDADE,
                    percentual_penalidade=0.0,
                    permitido=True,
                    descricao=(
                        "Cancelamento sem penalidade com antecedência igual ou superior a 24 horas."
                    ),
                ),
                RegraCancelamento(
                    antecedencia_minima=timedelta(hours=2),
                    nivel=NivelPenalidade.PENALIDADE_PARCIAL,
                    percentual_penalidade=50.0,
                    permitido=True,
                    descricao=(
                        "Cancelamento com penalidade parcial (50%) entre 2 horas e 24 horas de antecedência."
                    ),
                ),
                RegraCancelamento(
                    antecedencia_minima=timedelta(0),
                    nivel=NivelPenalidade.PENALIDADE_INTEGRAL,
                    percentual_penalidade=100.0,
                    permitido=not bloquear_abaixo_de_2h,
                    descricao=(
                        "Cancelamento bloqueado com menos de 2 horas de antecedência."
                        if bloquear_abaixo_de_2h
                        else "Cancelamento com penalidade integral (100%) com menos de 2 horas de antecedência."
                    ),
                ),
            )
        else:
            regras_selecionadas = regras

        if not regras_selecionadas:
            raise DadosInvalidosError(
                "A política de cancelamento deve possuir ao menos uma regra."
            )

        antecedencias_vistas: set[timedelta] = set()
        for regra in regras_selecionadas:
            if not isinstance(regra, RegraCancelamento):
                raise DadosInvalidosError(
                    "Todas as regras devem ser instâncias de RegraCancelamento."
                )
            if regra.antecedencia_minima in antecedencias_vistas:
                raise DadosInvalidosError(
                    "Não são permitidas regras com a mesma antecedência mínima."
                )
            antecedencias_vistas.add(regra.antecedencia_minima)

        if timedelta(0) not in antecedencias_vistas:
            raise DadosInvalidosError(
                "As regras devem incluir uma regra base com antecedência mínima igual a zero."
            )

        self._regras: tuple[RegraCancelamento, ...] = tuple(
            sorted(
                regras_selecionadas,
                key=lambda r: r.antecedencia_minima,
                reverse=True,
            )
        )

    @property
    def regras(self) -> tuple[RegraCancelamento, ...]:
        return self._regras

    def avaliar(
        self, reserva: Reserva, momento_cancelamento: datetime
    ) -> ResultadoCancelamento:
        if not reserva.esta_ativa:
            raise ReservaJaCanceladaError(
                f"A reserva '{reserva.identificador}' já foi cancelada."
            )

        momento = _validar_datetime_naive(momento_cancelamento, "momento_cancelamento")
        antecedencia = reserva.inicio_completo - momento

        if antecedencia <= timedelta(0):
            if momento >= reserva.fim_completo:
                raise ReservaJaIniciadaError(
                    f"A reserva '{reserva.identificador}' já foi encerrada e não pode ser cancelada."
                )
            raise ReservaJaIniciadaError(
                f"A reserva '{reserva.identificador}' já foi iniciada e não pode ser cancelada."
            )

        for regra in self._regras:
            if antecedencia >= regra.antecedencia_minima:
                if not regra.permitido:
                    raise CancelamentoBloqueadoPorPoliticaError(
                        regra.descricao
                        or "O cancelamento foi bloqueado pela política vigente."
                    )
                return ResultadoCancelamento(
                    reserva_id=reserva.identificador,
                    cancelado_em=momento,
                    antecedencia=antecedencia,
                    nivel_penalidade=regra.nivel,
                    percentual_penalidade=regra.percentual_penalidade,
                    descricao=regra.descricao,
                )

        raise CancelamentoBloqueadoPorPoliticaError(
            "Nenhuma regra aplicável foi encontrada na política de cancelamento."
        )


# =============================================================================
# Serviço / Sistema de Agendamento
# =============================================================================


class SistemaAgendamento:
    """Coordena o cadastro de salas, criação e cancelamento de reservas e disponibilidade."""

    def __init__(
        self,
        duracao_minima_padrao: timedelta = timedelta(minutes=15),
        duracao_maxima_padrao: Optional[timedelta] = timedelta(hours=8),
        politica_cancelamento: Optional[PoliticaCancelamento] = None,
        permitir_reservas_passadas: bool = True,
    ) -> None:
        self._duracao_minima_padrao: timedelta = _validar_timedelta_positivo(
            duracao_minima_padrao, "duracao_minima_padrao"
        )
        if duracao_maxima_padrao is not None:
            dur_max = _validar_timedelta_positivo(
                duracao_maxima_padrao, "duracao_maxima_padrao"
            )
            if dur_max < self._duracao_minima_padrao:
                raise DuracaoInvalidaError(
                    "A duração máxima padrão não pode ser inferior à duração mínima padrão."
                )
            self._duracao_maxima_padrao: Optional[timedelta] = dur_max
        else:
            self._duracao_maxima_padrao = None

        if politica_cancelamento is None:
            self._politica_cancelamento: PoliticaCancelamento = (
                PoliticaCancelamentoPorAntecedencia()
            )
        elif isinstance(politica_cancelamento, PoliticaCancelamento):
            self._politica_cancelamento = politica_cancelamento
        else:
            raise DadosInvalidosError(
                "A política de cancelamento deve herdar de PoliticaCancelamento."
            )

        if not isinstance(permitir_reservas_passadas, bool):
            raise DadosInvalidosError(
                "O campo 'permitir_reservas_passadas' deve ser booleano."
            )
        self._permitir_reservas_passadas: bool = permitir_reservas_passadas

        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}
        self._reservas_por_sala_data: dict[tuple[str, date], list[Reserva]] = defaultdict(
            list
        )

    @property
    def duracao_minima_padrao(self) -> timedelta:
        return self._duracao_minima_padrao

    @property
    def duracao_maxima_padrao(self) -> Optional[timedelta]:
        return self._duracao_maxima_padrao

    @property
    def politica_cancelamento(self) -> PoliticaCancelamento:
        return self._politica_cancelamento

    @property
    def permitir_reservas_passadas(self) -> bool:
        return self._permitir_reservas_passadas

    def _resolver_limites_duracao(self, sala: Sala) -> tuple[timedelta, Optional[timedelta]]:
        dur_min = (
            sala.duracao_minima
            if sala.duracao_minima is not None
            else self._duracao_minima_padrao
        )
        dur_max = (
            sala.duracao_maxima
            if sala.duracao_maxima is not None
            else self._duracao_maxima_padrao
        )
        return dur_min, dur_max

    def _gerar_identificador_reserva(self) -> str:
        while True:
            novo_id = f"RES-{uuid.uuid4().hex[:10].upper()}"
            if novo_id not in self._reservas:
                return novo_id

    # -------------------------------------------------------------------------
    # Cadastro e Consulta de Salas
    # -------------------------------------------------------------------------

    def registrar_sala(self, sala: Sala) -> Sala:
        """Registra uma instância existente de Sala no sistema."""
        if not isinstance(sala, Sala):
            raise DadosInvalidosError("O objeto informado deve ser uma instância de Sala.")
        if sala.identificador in self._salas:
            raise SalaJaCadastradaError(
                f"Já existe uma sala cadastrada com o identificador '{sala.identificador}'."
            )

        dur_min, dur_max = self._resolver_limites_duracao(sala)
        if dur_max is not None and dur_max < dur_min:
            raise DuracaoInvalidaError(
                f"Os limites de duração efetivos da sala '{sala.identificador}' são inconsistentes "
                f"(mínima={dur_min}, máxima={dur_max})."
            )
        if dur_min > sala.horario_funcionamento.duracao:
            raise DuracaoInvalidaError(
                f"A duração mínima efetiva ({dur_min}) excede o funcionamento da sala "
                f"'{sala.identificador}' ({sala.horario_funcionamento.duracao})."
            )

        self._salas[sala.identificador] = sala
        return sala

    def cadastrar_sala(
        self,
        identificador: str,
        nome: str,
        capacidade: int,
        horario_abertura: time,
        horario_fechamento: time,
        recursos: Iterable[str] = (),
        duracao_minima: Optional[timedelta] = None,
        duracao_maxima: Optional[timedelta] = None,
    ) -> Sala:
        """Cria e registra uma nova sala ou consultório."""
        if isinstance(recursos, (str, bytes)):
            raise DadosInvalidosError(
                "Os recursos devem ser informados como coleção de textos, não como string única."
            )
        try:
            recursos_iter = iter(recursos)
        except TypeError as exc:
            raise DadosInvalidosError("O campo 'recursos' deve ser iterável.") from exc

        sala = Sala(
            identificador=identificador,
            nome=nome,
            capacidade=capacidade,
            horario_abertura=horario_abertura,
            horario_fechamento=horario_fechamento,
            recursos=frozenset(_validar_texto(r, "recurso") for r in recursos_iter),
            duracao_minima=duracao_minima,
            duracao_maxima=duracao_maxima,
        )
        return self.registrar_sala(sala)

    def obter_sala(self, sala_id: str) -> Sala:
        """Retorna a sala correspondente ao identificador informado."""
        chave = _validar_texto(sala_id, "sala_id")
        sala = self._salas.get(chave)
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala '{chave}' não encontrada.")
        return sala

    def listar_salas(
        self,
        recurso: Optional[str] = None,
        capacidade_minima: Optional[int] = None,
    ) -> list[Sala]:
        """Lista salas cadastradas aplicando filtros opcionais por recurso e capacidade."""
        capacidade_alvo = (
            _validar_inteiro_positivo(capacidade_minima, "capacidade_minima")
            if capacidade_minima is not None
            else None
        )
        recurso_alvo = _validar_texto(recurso, "recurso") if recurso is not None else None

        resultado = [
            sala
            for sala in self._salas.values()
            if (capacidade_alvo is None or sala.capacidade >= capacidade_alvo)
            and (recurso_alvo is None or sala.possui_recurso(recurso_alvo))
        ]
        resultado.sort(key=lambda s: s.identificador)
        return resultado

    # -------------------------------------------------------------------------
    # Criação, Consulta e Cancelamento de Reservas
    # -------------------------------------------------------------------------

    def criar_reserva(
        self,
        sala_id: str,
        solicitante: str,
        data: date,
        hora_inicio: time,
        hora_fim: time,
        participantes: Optional[int] = None,
        agora: Optional[datetime] = None,
    ) -> Reserva:
        """Cria uma nova reserva validando horários, duração, capacidade e conflitos."""
        sala = self.obter_sala(sala_id)
        solicitante_limpo = _validar_texto(solicitante, "solicitante")
        data_validada = _validar_data(data, "data")
        faixa = FaixaHorario(hora_inicio, hora_fim)

        if not sala.horario_funcionamento.contem(faixa):
            raise ForaDoHorarioFuncionamentoError(
                f"A faixa {faixa} está fora do horário de funcionamento da sala "
                f"'{sala.identificador}' ({sala.horario_funcionamento})."
            )

        dur_min, dur_max = self._resolver_limites_duracao(sala)
        if faixa.duracao < dur_min:
            raise DuracaoInvalidaError(
                f"A duração solicitada ({faixa.duracao}) é inferior ao mínimo permitido ({dur_min})."
            )
        if dur_max is not None and faixa.duracao > dur_max:
            raise DuracaoInvalidaError(
                f"A duração solicitada ({faixa.duracao}) excede o máximo permitido ({dur_max})."
            )

        participantes_validados: Optional[int] = None
        if participantes is not None:
            participantes_validados = _validar_inteiro_positivo(
                participantes, "participantes"
            )
            if participantes_validados > sala.capacidade:
                raise CapacidadeExcedidaError(
                    f"Quantidade de participantes ({participantes_validados}) excede a "
                    f"capacidade da sala '{sala.identificador}' ({sala.capacidade})."
                )

        momento_atual = (
            _validar_datetime_naive(agora, "agora")
            if agora is not None
            else datetime.now()
        )
        if not self._permitir_reservas_passadas:
            inicio_reserva = datetime.combine(data_validada, faixa.inicio)
            if inicio_reserva < momento_atual:
                raise DadosInvalidosError(
                    "Não é permitido realizar reservas para datas ou horários passados."
                )

        chave = (sala.identificador, data_validada)
        conflitos = tuple(
            reserva
            for reserva in self._reservas_por_sala_data[chave]
            if reserva.conflita_com(sala.identificador, data_validada, faixa)
        )
        if conflitos:
            faixas_conflito = ", ".join(str(c.faixa) for c in conflitos)
            raise ConflitoHorarioError(
                f"Conflito de horário na sala '{sala.identificador}' em "
                f"{data_validada.isoformat()} para {faixa} (conflita com: {faixas_conflito}).",
                conflitos=conflitos,
            )

        reserva = Reserva(
            identificador=self._gerar_identificador_reserva(),
            sala_id=sala.identificador,
            solicitante=solicitante_limpo,
            data=data_validada,
            faixa=faixa,
            participantes=participantes_validados,
            criada_em=momento_atual,
        )
        self._reservas[reserva.identificador] = reserva
        self._reservas_por_sala_data[chave].append(reserva)
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Retorna a reserva correspondente ao identificador informado."""
        chave = _validar_texto(reserva_id, "reserva_id")
        reserva = self._reservas.get(chave)
        if reserva is None:
            raise ReservaNaoEncontradaError(f"Reserva '{chave}' não encontrada.")
        return reserva

    def listar_reservas(
        self,
        sala_id: Optional[str] = None,
        data: Optional[date] = None,
        status: Optional[StatusReserva] = None,
        solicitante: Optional[str] = None,
    ) -> list[Reserva]:
        """Lista reservas ordenadas cronologicamente com filtros opcionais."""
        sala_alvo = _validar_texto(sala_id, "sala_id") if sala_id is not None else None
        data_alvo = _validar_data(data, "data") if data is not None else None
        if status is not None and not isinstance(status, StatusReserva):
            raise DadosInvalidosError("Status inválido.")
        solicitante_alvo = (
            _validar_texto(solicitante, "solicitante").casefold()
            if solicitante is not None
            else None
        )

        if sala_alvo is not None and data_alvo is not None:
            candidatas: Iterable[Reserva] = self._reservas_por_sala_data.get(
                (sala_alvo, data_alvo), ()
            )
        else:
            candidatas = self._reservas.values()

        resultado = [
            r
            for r in candidatas
            if (sala_alvo is None or r.sala_id == sala_alvo)
            and (data_alvo is None or r.data == data_alvo)
            and (status is None or r.status == status)
            and (
                solicitante_alvo is None
                or r.solicitante.casefold() == solicitante_alvo
            )
        ]
        resultado.sort(key=lambda r: (r.data, r.faixa.inicio, r.faixa.fim, r.sala_id))
        return resultado

    def cancelar_reserva(
        self,
        reserva_id: str,
        momento_cancelamento: Optional[datetime] = None,
    ) -> ResultadoCancelamento:
        """Cancela uma reserva ativa segundo a política vigente e libera seu horário."""
        reserva = self.obter_reserva(reserva_id)
        if not reserva.esta_ativa:
            raise ReservaJaCanceladaError(
                f"A reserva '{reserva.identificador}' já foi cancelada anteriormente."
            )

        momento = (
            _validar_datetime_naive(momento_cancelamento, "momento_cancelamento")
            if momento_cancelamento is not None
            else datetime.now()
        )
        resultado = self._politica_cancelamento.avaliar(reserva, momento)
        reserva.registrar_cancelamento(resultado)
        return resultado

    # -------------------------------------------------------------------------
    # Listagem de Horários Disponíveis
    # -------------------------------------------------------------------------

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data: date,
        duracao_minima: Optional[timedelta] = None,
    ) -> list[FaixaHorario]:
        """Lista em ordem cronológica as faixas livres da sala na data informada."""
        sala = self.obter_sala(sala_id)
        data_validada = _validar_data(data, "data")

        if duracao_minima is not None:
            duracao_alvo = _validar_timedelta_positivo(duracao_minima, "duracao_minima")
        else:
            duracao_alvo, _ = self._resolver_limites_duracao(sala)

        reservas_ativas = sorted(
            (
                r
                for r in self._reservas_por_sala_data.get(
                    (sala.identificador, data_validada), ()
                )
                if r.esta_ativa
            ),
            key=lambda r: (r.faixa.inicio, r.faixa.fim),
        )

        faixas_livres: list[FaixaHorario] = []
        cursor = sala.horario_abertura

        for reserva in reservas_ativas:
            if reserva.faixa.inicio > cursor:
                limite = min(reserva.faixa.inicio, sala.horario_fechamento)
                if limite > cursor:
                    lacuna = FaixaHorario(cursor, limite)
                    if lacuna.duracao >= duracao_alvo:
                        faixas_livres.append(lacuna)
            if reserva.faixa.fim > cursor:
                cursor = reserva.faixa.fim

        if cursor < sala.horario_fechamento:
            lacuna_final = FaixaHorario(cursor, sala.horario_fechamento)
            if lacuna_final.duracao >= duracao_alvo:
                faixas_livres.append(lacuna_final)

        return faixas_livres


# =============================================================================
# Verificação e Demonstração de Uso
# =============================================================================


def _executar_verificacoes() -> None:
    sistema = SistemaAgendamento(
        duracao_minima_padrao=timedelta(minutes=30),
        duracao_maxima_padrao=timedelta(hours=4),
    )

    sistema.cadastrar_sala(
        identificador="CONS-01",
        nome="Consultório de Cardiologia",
        capacidade=3,
        horario_abertura=time(8, 0),
        horario_fechamento=time(18, 0),
        recursos=["maca", "eletrocardiógrafo", "computador"],
    )
    sistema.cadastrar_sala(
        identificador="SALA-02",
        nome="Sala de Reuniões Executiva",
        capacidade=10,
        horario_abertura=time(9, 0),
        horario_fechamento=time(17, 0),
        recursos=["projetor", "quadro-branco"],
        duracao_minima=timedelta(hours=1),
    )

    dia = date(2026, 12, 10)

    # Criação de reservas e adjacência permitida
    r1 = sistema.criar_reserva("CONS-01", "Dra. Ana", dia, time(9, 0), time(10, 0), participantes=2)
    r2 = sistema.criar_reserva("CONS-01", "Dr. Bruno", dia, time(10, 0), time(11, 30))
    r3 = sistema.criar_reserva("CONS-01", "Dra. Carla", dia, time(8, 0), time(9, 0), participantes=3)
    r4 = sistema.criar_reserva("CONS-01", "Dr. Eduardo", dia, time(12, 0), time(13, 0))
    _ = sistema.criar_reserva("SALA-02", "Equipe Produto", dia, time(9, 0), time(11, 0), participantes=8)

    # Detecção automática de conflitos
    for inicio_c, fim_c in (
        (time(9, 30), time(10, 30)),
        (time(8, 30), time(9, 15)),
        (time(10, 15), time(11, 0)),
        (time(9, 0), time(10, 0)),
    ):
        try:
            sistema.criar_reserva("CONS-01", "Conflito", dia, inicio_c, fim_c)
            raise AssertionError("Conflito deveria ter sido bloqueado.")
        except ConflitoHorarioError:
            pass

    # Validações de horário de funcionamento, duração e capacidade
    for tentativa in (
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(12, 0), time(12, 0)),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(14, 0), time(13, 0)),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(7, 30), time(8, 30)),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(17, 30), time(18, 30)),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(13, 0), time(13, 15)),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(13, 0), time(18, 0)),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(13, 0), time(14, 0), participantes=4),
        lambda: sistema.criar_reserva("CONS-01", "X", dia, time(13, 0), time(14, 0), participantes=0),
    ):
        try:
            tentativa()
            raise AssertionError("Validação deveria ter falhado.")
        except DadosInvalidosError:
            pass

    # Disponibilidade cronológica considerando duração mínima solicitada
    livres_30m = sistema.listar_horarios_disponiveis("CONS-01", dia, timedelta(minutes=30))
    assert livres_30m == [
        FaixaHorario(time(11, 30), time(12, 0)),
        FaixaHorario(time(13, 0), time(18, 0)),
    ]
    livres_45m = sistema.listar_horarios_disponiveis("CONS-01", dia, timedelta(minutes=45))
    assert livres_45m == [FaixaHorario(time(13, 0), time(18, 0))]

    # Política de cancelamento: >= 24h (0%), 2h..24h (50%), < 2h (100%)
    res1 = sistema.cancelar_reserva(r1.identificador, datetime(2026, 12, 9, 9, 0))
    assert res1.nivel_penalidade == NivelPenalidade.SEM_PENALIDADE
    assert res1.percentual_penalidade == 0.0
    assert r1.status == StatusReserva.CANCELADA

    # Liberação do horário cancelado para nova reserva
    _ = sistema.criar_reserva("CONS-01", "Dr. Diego", dia, time(9, 0), time(10, 0), participantes=1)

    res2 = sistema.cancelar_reserva(r2.identificador, datetime(2026, 12, 10, 8, 0))
    assert res2.nivel_penalidade == NivelPenalidade.PENALIDADE_PARCIAL
    assert res2.percentual_penalidade == 50.0

    res4 = sistema.cancelar_reserva(r4.identificador, datetime(2026, 12, 10, 10, 30))
    assert res4.nivel_penalidade == NivelPenalidade.PENALIDADE_INTEGRAL
    assert res4.percentual_penalidade == 100.0

    # Bloqueio de cancelamento duplicado ou para reserva iniciada/encerrada
    try:
        sistema.cancelar_reserva(r1.identificador, datetime(2026, 12, 9, 8, 0))
        raise AssertionError("Cancelamento duplicado deveria falhar.")
    except ReservaJaCanceladaError:
        pass

    for momento_invalido in (
        datetime(2026, 12, 10, 8, 0),
        datetime(2026, 12, 10, 8, 30),
        datetime(2026, 12, 10, 9, 30),
    ):
        try:
            sistema.cancelar_reserva(r3.identificador, momento_invalido)
            raise AssertionError("Cancelamento de reserva iniciada/encerrada deveria falhar.")
        except ReservaJaIniciadaError:
            pass

    # Disponibilidade atualizada após cancelamentos e nova reserva
    assert sistema.listar_horarios_disponiveis("CONS-01", dia) == [
        FaixaHorario(time(10, 0), time(18, 0))
    ]

    # Política com bloqueio abaixo de 2h
    sistema_restrito = SistemaAgendamento(
        politica_cancelamento=PoliticaCancelamentoPorAntecedencia(bloquear_abaixo_de_2h=True)
    )
    sistema_restrito.cadastrar_sala("S1", "Sala Única", 4, time(8, 0), time(18, 0))
    reserva_restrita = sistema_restrito.criar_reserva("S1", "Paciente", dia, time(14, 0), time(15, 0))
    try:
        sistema_restrito.cancelar_reserva(reserva_restrita.identificador, datetime(2026, 12, 10, 13, 0))
        raise AssertionError("Cancelamento com menos de 2h deveria ser bloqueado.")
    except CancelamentoBloqueadoPorPoliticaError:
        pass

    print("Todas as verificações do sistema de agendamento passaram com sucesso.")


if __name__ == "__main__":
    _executar_verificacoes()
