from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo as TzInfo
from enum import Enum
from typing import Dict, Iterable, List, Optional, Set, Tuple
from uuid import uuid4


class AgendamentoError(Exception):
    """Exceção base para erros no sistema de agendamento."""


class ValidacaoError(AgendamentoError, ValueError):
    """Lançada quando parâmetros ou regras de domínio são inválidos."""


class SalaJaCadastradaError(AgendamentoError):
    """Lançada ao tentar cadastrar uma sala com identificador já existente."""


class SalaNaoEncontradaError(AgendamentoError, LookupError):
    """Lançada quando uma sala solicitada não está cadastrada."""


class ReservaNaoEncontradaError(AgendamentoError, LookupError):
    """Lançada quando uma reserva solicitada não existe."""


class CancelamentoNaoPermitidoError(AgendamentoError):
    """Lançada quando uma reserva não pode ser cancelada pela política ou estado atual."""


class ConflitoHorarioError(AgendamentoError):
    """Lançada quando uma tentativa de reserva sobrepõe reservas ativas existentes."""

    def __init__(self, mensagem: str, conflitos: Tuple[Reserva, ...] = ()) -> None:
        super().__init__(mensagem)
        self.conflitos = conflitos


class StatusReserva(str, Enum):
    """Estados possíveis do ciclo de vida de uma reserva."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class TipoPenalidade(str, Enum):
    """Classificação de penalidade aplicada no cancelamento."""

    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


def _validar_texto_nao_vazio(valor: object, nome_campo: str) -> str:
    if not isinstance(valor, str):
        raise ValidacaoError(f"'{nome_campo}' deve ser uma string.")
    texto = valor.strip()
    if not texto:
        raise ValidacaoError(f"'{nome_campo}' não pode ser vazio.")
    return texto


def _validar_inteiro_positivo(valor: object, nome_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValidacaoError(f"'{nome_campo}' deve ser um número inteiro.")
    if valor <= 0:
        raise ValidacaoError(f"'{nome_campo}' deve ser maior que zero.")
    return valor


def _validar_data(valor: object, nome_campo: str) -> date:
    if not isinstance(valor, date) or isinstance(valor, datetime):
        raise ValidacaoError(f"'{nome_campo}' deve ser uma instância de datetime.date.")
    return valor


def _validar_time_sem_fuso(valor: object, nome_campo: str) -> time:
    if not isinstance(valor, time):
        raise ValidacaoError(f"'{nome_campo}' deve ser uma instância de datetime.time.")
    if valor.tzinfo is not None:
        raise ValidacaoError(f"'{nome_campo}' não deve possuir fuso horário (tzinfo).")
    return valor


def _validar_duracao_positiva(valor: object, nome_campo: str) -> timedelta:
    if not isinstance(valor, timedelta):
        raise ValidacaoError(f"'{nome_campo}' deve ser uma instância de datetime.timedelta.")
    if valor <= timedelta(0):
        raise ValidacaoError(f"'{nome_campo}' deve ser maior que zero.")
    return valor


def _normalizar_datetime_para_fuso(dt: object, tz: Optional[TzInfo]) -> datetime:
    if not isinstance(dt, datetime):
        raise ValidacaoError("O instante informado deve ser uma instância de datetime.datetime.")
    if tz is None:
        if dt.tzinfo is not None:
            return dt.astimezone().replace(tzinfo=None)
        return dt
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _formatar_hora(valor: time) -> str:
    if valor.second == 0 and valor.microsecond == 0:
        return valor.strftime("%H:%M")
    return valor.strftime("%H:%M:%S")


def _formatar_duracao(duracao: timedelta) -> str:
    total_segundos = int(duracao.total_seconds())
    horas, resto = divmod(total_segundos, 3600)
    minutos, segundos = divmod(resto, 60)
    partes: List[str] = []
    if horas:
        partes.append(f"{horas}h")
    if minutos:
        partes.append(f"{minutos}min")
    if segundos or not partes:
        partes.append(f"{segundos}s")
    return " ".join(partes)


@dataclass(frozen=True, order=True)
class FaixaHorario:
    """Representa um intervalo contínuo de tempo dentro de um mesmo dia."""

    hora_inicio: time
    hora_fim: time

    def __post_init__(self) -> None:
        _validar_time_sem_fuso(self.hora_inicio, "hora_inicio")
        _validar_time_sem_fuso(self.hora_fim, "hora_fim")
        if self.hora_inicio >= self.hora_fim:
            raise ValidacaoError(
                "O horário de início deve ser estritamente anterior ao horário de término."
            )

    @property
    def duracao(self) -> timedelta:
        base = date.min
        return datetime.combine(base, self.hora_fim) - datetime.combine(base, self.hora_inicio)

    def sobrepoe(self, outra: FaixaHorario) -> bool:
        """Indica se há sobreposição total ou parcial; intervalos adjacentes não sobrepõem."""
        if not isinstance(outra, FaixaHorario):
            raise ValidacaoError("A comparação exige outra instância de FaixaHorario.")
        return self.hora_inicio < outra.hora_fim and outra.hora_inicio < self.hora_fim

    def contem(self, outra: FaixaHorario) -> bool:
        """Indica se esta faixa contém integralmente a faixa informada."""
        if not isinstance(outra, FaixaHorario):
            raise ValidacaoError("A comparação exige outra instância de FaixaHorario.")
        return self.hora_inicio <= outra.hora_inicio and outra.hora_fim <= self.hora_fim

    def adjacente_a(self, outra: FaixaHorario) -> bool:
        """Indica se uma faixa termina exatamente quando a outra começa."""
        if not isinstance(outra, FaixaHorario):
            raise ValidacaoError("A comparação exige outra instância de FaixaHorario.")
        return self.hora_fim == outra.hora_inicio or outra.hora_fim == self.hora_inicio

    def __str__(self) -> str:
        return f"{_formatar_hora(self.hora_inicio)} - {_formatar_hora(self.hora_fim)}"


class Sala:
    """Representa uma sala ou consultório disponível para reservas."""

    def __init__(
        self,
        id: str,
        nome: str,
        capacidade: int,
        horario_abertura: time,
        horario_fechamento: time,
        recursos: Optional[Iterable[str]] = None,
        duracao_minima: Optional[timedelta] = None,
        duracao_maxima: Optional[timedelta] = None,
    ) -> None:
        self._id = _validar_texto_nao_vazio(id, "id")
        self._nome = _validar_texto_nao_vazio(nome, "nome")
        self._capacidade = _validar_inteiro_positivo(capacidade, "capacidade")
        self._horario_funcionamento = FaixaHorario(horario_abertura, horario_fechamento)
        self._recursos = self._normalizar_recursos(recursos)
        self._recursos_chave = frozenset(recurso.casefold() for recurso in self._recursos)

        if duracao_minima is not None:
            _validar_duracao_positiva(duracao_minima, "duracao_minima")
        if duracao_maxima is not None:
            _validar_duracao_positiva(duracao_maxima, "duracao_maxima")
        if duracao_minima is not None and duracao_maxima is not None:
            if duracao_minima > duracao_maxima:
                raise ValidacaoError(
                    "duracao_minima da sala não pode ser superior à duracao_maxima."
                )

        self._duracao_minima = duracao_minima
        self._duracao_maxima = duracao_maxima

    @staticmethod
    def _normalizar_recursos(recursos: Optional[Iterable[str]]) -> Tuple[str, ...]:
        if recursos is None:
            return ()
        if isinstance(recursos, (str, bytes)):
            raise ValidacaoError("recursos deve ser uma coleção de textos, não uma string única.")
        vistos: Set[str] = set()
        normalizados: List[str] = []
        for item in recursos:
            if not isinstance(item, str):
                raise ValidacaoError("Cada recurso disponível deve ser uma string.")
            limpo = item.strip()
            if not limpo:
                continue
            chave = limpo.casefold()
            if chave not in vistos:
                vistos.add(chave)
                normalizados.append(limpo)
        return tuple(normalizados)

    @property
    def id(self) -> str:
        return self._id

    @property
    def nome(self) -> str:
        return self._nome

    @property
    def capacidade(self) -> int:
        return self._capacidade

    @property
    def recursos(self) -> Tuple[str, ...]:
        return self._recursos

    @property
    def horario_abertura(self) -> time:
        return self._horario_funcionamento.hora_inicio

    @property
    def horario_fechamento(self) -> time:
        return self._horario_funcionamento.hora_fim

    @property
    def horario_funcionamento(self) -> FaixaHorario:
        return self._horario_funcionamento

    @property
    def duracao_minima(self) -> Optional[timedelta]:
        return self._duracao_minima

    @property
    def duracao_maxima(self) -> Optional[timedelta]:
        return self._duracao_maxima

    def comporta(self, participantes: Optional[int]) -> bool:
        """Verifica se a quantidade opcional de participantes cabe na capacidade da sala."""
        if participantes is None:
            return True
        _validar_inteiro_positivo(participantes, "participantes")
        return participantes <= self._capacidade

    def possui_recurso(self, recurso: str) -> bool:
        """Verifica se a sala possui determinado recurso (comparação case-insensitive)."""
        limpo = _validar_texto_nao_vazio(recurso, "recurso")
        return limpo.casefold() in self._recursos_chave

    def possui_recursos(self, recursos: Iterable[str]) -> bool:
        """Verifica se a sala possui todos os recursos informados."""
        if isinstance(recursos, (str, bytes)):
            raise ValidacaoError("recursos deve ser uma coleção de textos, não uma string única.")
        return all(self.possui_recurso(recurso) for recurso in recursos)

    def esta_no_horario_funcionamento(self, faixa: FaixaHorario) -> bool:
        """Verifica se a faixa está integralmente contida no funcionamento da sala."""
        if not isinstance(faixa, FaixaHorario):
            raise ValidacaoError("faixa deve ser uma instância de FaixaHorario.")
        return self._horario_funcionamento.contem(faixa)

    def __repr__(self) -> str:
        return (
            f"Sala(id={self._id!r}, nome={self._nome!r}, capacidade={self._capacidade}, "
            f"horario={str(self._horario_funcionamento)!r}, recursos={self._recursos!r})"
        )


@dataclass(frozen=True)
class RegistroCancelamento:
    """Registra detalhes e penalidade aplicada ao cancelar uma reserva."""

    reserva_id: str
    cancelada_em: datetime
    antecedencia: timedelta
    tipo_penalidade: TipoPenalidade
    percentual_penalidade: float
    motivo: Optional[str] = None
    descricao: str = ""


class Reserva:
    """Representa uma reserva de sala em uma data e faixa de horário."""

    def __init__(
        self,
        id: str,
        sala_id: str,
        solicitante: str,
        data: date,
        hora_inicio: time,
        hora_fim: time,
        participantes: Optional[int] = None,
        observacoes: Optional[str] = None,
        criada_em: Optional[datetime] = None,
        tzinfo: Optional[TzInfo] = None,
    ) -> None:
        self._id = _validar_texto_nao_vazio(id, "id")
        self._sala_id = _validar_texto_nao_vazio(sala_id, "sala_id")
        self._solicitante = _validar_texto_nao_vazio(solicitante, "solicitante")
        self._data = _validar_data(data, "data")
        self._faixa = FaixaHorario(hora_inicio, hora_fim)

        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")
        self._participantes = participantes

        if observacoes is not None and not isinstance(observacoes, str):
            raise ValidacaoError("'observacoes' deve ser uma string ou None.")
        obs_limpa = observacoes.strip() if observacoes is not None else None
        self._observacoes = obs_limpa if obs_limpa else None

        self._tzinfo = tzinfo
        if criada_em is None:
            self._criada_em = datetime.now(tzinfo) if tzinfo is not None else datetime.now()
        else:
            self._criada_em = _normalizar_datetime_para_fuso(criada_em, tzinfo)

        self._status = StatusReserva.ATIVA
        self._cancelamento: Optional[RegistroCancelamento] = None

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
    def hora_inicio(self) -> time:
        return self._faixa.hora_inicio

    @property
    def hora_fim(self) -> time:
        return self._faixa.hora_fim

    @property
    def faixa(self) -> FaixaHorario:
        return self._faixa

    @property
    def participantes(self) -> Optional[int]:
        return self._participantes

    @property
    def observacoes(self) -> Optional[str]:
        return self._observacoes

    @property
    def criada_em(self) -> datetime:
        return self._criada_em

    @property
    def tzinfo(self) -> Optional[TzInfo]:
        return self._tzinfo

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def cancelamento(self) -> Optional[RegistroCancelamento]:
        return self._cancelamento

    @property
    def ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    @property
    def inicio_dt(self) -> datetime:
        return datetime.combine(self._data, self._faixa.hora_inicio, tzinfo=self._tzinfo)

    @property
    def fim_dt(self) -> datetime:
        return datetime.combine(self._data, self._faixa.hora_fim, tzinfo=self._tzinfo)

    @property
    def duracao(self) -> timedelta:
        return self._faixa.duracao

    def conflita_com(self, outra: Reserva) -> bool:
        """Verifica conflito de sobreposição com outra reserva ativa na mesma sala e data."""
        if not isinstance(outra, Reserva):
            raise ValidacaoError("A comparação exige outra instância de Reserva.")
        if not (self.ativa and outra.ativa):
            return False
        if self._sala_id != outra._sala_id or self._data != outra._data:
            return False
        return self._faixa.sobrepoe(outra._faixa)

    def marcar_cancelada(self, registro: RegistroCancelamento) -> None:
        """Transiciona a reserva ativa para cancelada associando o registro de cancelamento."""
        if not self.ativa:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{self._id}' já se encontra cancelada."
            )
        if not isinstance(registro, RegistroCancelamento) or registro.reserva_id != self._id:
            raise ValidacaoError("Registro de cancelamento incompatível com a reserva.")
        self._status = StatusReserva.CANCELADA
        self._cancelamento = registro

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._id!r}, sala_id={self._sala_id!r}, "
            f"solicitante={self._solicitante!r}, data={self._data.isoformat()!r}, "
            f"faixa={str(self._faixa)!r}, status={self._status.value!r})"
        )


@dataclass(frozen=True)
class ResultadoAvaliacaoCancelamento:
    """Resultado da avaliação da política de cancelamento para uma reserva."""

    permitido: bool
    tipo_penalidade: TipoPenalidade
    percentual_penalidade: float
    antecedencia: timedelta
    descricao: str


class PoliticaCancelamento(ABC):
    """Contrato base para implementação de políticas de cancelamento."""

    @abstractmethod
    def avaliar(
        self,
        reserva: Reserva,
        momento_cancelamento: datetime,
    ) -> ResultadoAvaliacaoCancelamento:
        """Avalia permissão e penalidade de cancelamento conforme antecedência."""


class PoliticaCancelamentoPorAntecedencia(PoliticaCancelamento):
    """Política escalonada baseada na antecedência até o início da reserva.

    Faixas padrão:
    - >= 24 horas: sem penalidade (0%).
    - >= 2 horas e < 24 horas: penalidade parcial (50%).
    - < 2 horas: penalidade integral (100%) ou bloqueio, conforme configuração.
    """

    def __init__(
        self,
        antecedencia_sem_penalidade: timedelta = timedelta(hours=24),
        antecedencia_penalidade_parcial: timedelta = timedelta(hours=2),
        percentual_penalidade_parcial: float = 50.0,
        percentual_penalidade_integral: float = 100.0,
        bloquear_abaixo_do_limite: bool = False,
    ) -> None:
        if (
            not isinstance(antecedencia_sem_penalidade, timedelta)
            or antecedencia_sem_penalidade <= timedelta(0)
        ):
            raise ValidacaoError("antecedencia_sem_penalidade deve ser um timedelta positivo.")
        if (
            not isinstance(antecedencia_penalidade_parcial, timedelta)
            or antecedencia_penalidade_parcial < timedelta(0)
        ):
            raise ValidacaoError(
                "antecedencia_penalidade_parcial deve ser um timedelta não negativo."
            )
        if antecedencia_penalidade_parcial > antecedencia_sem_penalidade:
            raise ValidacaoError(
                "antecedencia_penalidade_parcial não pode superar antecedencia_sem_penalidade."
            )
        if isinstance(percentual_penalidade_parcial, bool) or not isinstance(
            percentual_penalidade_parcial, (int, float)
        ):
            raise ValidacaoError("percentual_penalidade_parcial deve ser numérico.")
        if isinstance(percentual_penalidade_integral, bool) or not isinstance(
            percentual_penalidade_integral, (int, float)
        ):
            raise ValidacaoError("percentual_penalidade_integral deve ser numérico.")
        if not (0.0 <= percentual_penalidade_parcial <= 100.0):
            raise ValidacaoError("percentual_penalidade_parcial deve estar entre 0 e 100.")
        if not (0.0 <= percentual_penalidade_integral <= 100.0):
            raise ValidacaoError("percentual_penalidade_integral deve estar entre 0 e 100.")
        if percentual_penalidade_parcial > percentual_penalidade_integral:
            raise ValidacaoError(
                "percentual_penalidade_parcial não pode superar percentual_penalidade_integral."
            )
        if not isinstance(bloquear_abaixo_do_limite, bool):
            raise ValidacaoError("bloquear_abaixo_do_limite deve ser booleano.")

        self._antecedencia_sem_penalidade = antecedencia_sem_penalidade
        self._antecedencia_penalidade_parcial = antecedencia_penalidade_parcial
        self._percentual_penalidade_parcial = float(percentual_penalidade_parcial)
        self._percentual_penalidade_integral = float(percentual_penalidade_integral)
        self._bloquear_abaixo_do_limite = bloquear_abaixo_do_limite

    @property
    def antecedencia_sem_penalidade(self) -> timedelta:
        return self._antecedencia_sem_penalidade

    @property
    def antecedencia_penalidade_parcial(self) -> timedelta:
        return self._antecedencia_penalidade_parcial

    @property
    def percentual_penalidade_parcial(self) -> float:
        return self._percentual_penalidade_parcial

    @property
    def percentual_penalidade_integral(self) -> float:
        return self._percentual_penalidade_integral

    @property
    def bloquear_abaixo_do_limite(self) -> bool:
        return self._bloquear_abaixo_do_limite

    def avaliar(
        self,
        reserva: Reserva,
        momento_cancelamento: datetime,
    ) -> ResultadoAvaliacaoCancelamento:
        if not isinstance(reserva, Reserva):
            raise ValidacaoError("reserva deve ser uma instância de Reserva.")

        momento_norm = _normalizar_datetime_para_fuso(momento_cancelamento, reserva.tzinfo)
        antecedencia = reserva.inicio_dt - momento_norm

        if antecedencia <= timedelta(0):
            return ResultadoAvaliacaoCancelamento(
                permitido=False,
                tipo_penalidade=TipoPenalidade.PENALIDADE_INTEGRAL,
                percentual_penalidade=self._percentual_penalidade_integral,
                antecedencia=antecedencia,
                descricao="Cancelamento não permitido: a reserva já foi iniciada ou encerrada.",
            )

        if antecedencia >= self._antecedencia_sem_penalidade:
            return ResultadoAvaliacaoCancelamento(
                permitido=True,
                tipo_penalidade=TipoPenalidade.SEM_PENALIDADE,
                percentual_penalidade=0.0,
                antecedencia=antecedencia,
                descricao=(
                    f"Cancelamento sem penalidade "
                    f"(antecedência >= {_formatar_duracao(self._antecedencia_sem_penalidade)})."
                ),
            )

        if antecedencia >= self._antecedencia_penalidade_parcial:
            return ResultadoAvaliacaoCancelamento(
                permitido=True,
                tipo_penalidade=TipoPenalidade.PENALIDADE_PARCIAL,
                percentual_penalidade=self._percentual_penalidade_parcial,
                antecedencia=antecedencia,
                descricao=(
                    f"Cancelamento com penalidade parcial de "
                    f"{self._percentual_penalidade_parcial:g}%."
                ),
            )

        if self._bloquear_abaixo_do_limite:
            return ResultadoAvaliacaoCancelamento(
                permitido=False,
                tipo_penalidade=TipoPenalidade.PENALIDADE_INTEGRAL,
                percentual_penalidade=self._percentual_penalidade_integral,
                antecedencia=antecedencia,
                descricao=(
                    f"Cancelamento bloqueado: antecedência inferior a "
                    f"{_formatar_duracao(self._antecedencia_penalidade_parcial)}."
                ),
            )

        return ResultadoAvaliacaoCancelamento(
            permitido=True,
            tipo_penalidade=TipoPenalidade.PENALIDADE_INTEGRAL,
            percentual_penalidade=self._percentual_penalidade_integral,
            antecedencia=antecedencia,
            descricao=(
                f"Cancelamento com penalidade integral de "
                f"{self._percentual_penalidade_integral:g}%."
            ),
        )


class SistemaAgendamento:
    """Gerencia cadastro de salas, criação/cancelamento de reservas e disponibilidade."""

    def __init__(
        self,
        duracao_minima: timedelta = timedelta(minutes=15),
        duracao_maxima: timedelta = timedelta(hours=8),
        politica_cancelamento: Optional[PoliticaCancelamento] = None,
        permitir_reserva_retroativa: bool = True,
        tzinfo: Optional[TzInfo] = None,
    ) -> None:
        _validar_duracao_positiva(duracao_minima, "duracao_minima")
        _validar_duracao_positiva(duracao_maxima, "duracao_maxima")
        if duracao_minima > duracao_maxima:
            raise ValidacaoError("duracao_minima não pode ser maior que duracao_maxima.")
        if politica_cancelamento is not None and not isinstance(
            politica_cancelamento, PoliticaCancelamento
        ):
            raise ValidacaoError(
                "politica_cancelamento deve herdar de PoliticaCancelamento."
            )
        if not isinstance(permitir_reserva_retroativa, bool):
            raise ValidacaoError("permitir_reserva_retroativa deve ser booleano.")
        if tzinfo is not None and not isinstance(tzinfo, TzInfo):
            raise ValidacaoError("tzinfo deve ser uma instância de datetime.tzinfo ou None.")

        self._duracao_minima = duracao_minima
        self._duracao_maxima = duracao_maxima
        self._politica_cancelamento: PoliticaCancelamento = (
            politica_cancelamento or PoliticaCancelamentoPorAntecedencia()
        )
        self._permitir_reserva_retroativa = permitir_reserva_retroativa
        self._tzinfo = tzinfo

        self._salas: Dict[str, Sala] = {}
        self._reservas: Dict[str, Reserva] = {}
        self._indice_sala_data: Dict[Tuple[str, date], List[str]] = {}

    @property
    def duracao_minima(self) -> timedelta:
        return self._duracao_minima

    @property
    def duracao_maxima(self) -> timedelta:
        return self._duracao_maxima

    @property
    def politica_cancelamento(self) -> PoliticaCancelamento:
        return self._politica_cancelamento

    def _limites_duracao_sala(self, sala: Sala) -> Tuple[timedelta, timedelta]:
        duracao_min = (
            sala.duracao_minima if sala.duracao_minima is not None else self._duracao_minima
        )
        duracao_max = (
            sala.duracao_maxima if sala.duracao_maxima is not None else self._duracao_maxima
        )
        return duracao_min, duracao_max

    def _resolver_momento(self, momento: Optional[datetime]) -> datetime:
        if momento is None:
            return datetime.now(self._tzinfo) if self._tzinfo is not None else datetime.now()
        return _normalizar_datetime_para_fuso(momento, self._tzinfo)

    def _obter_reservas_ativas_sala_data(self, sala_id: str, data: date) -> List[Reserva]:
        ids = self._indice_sala_data.get((sala_id, data), ())
        ativas: List[Reserva] = []
        for reserva_id in ids:
            reserva = self._reservas[reserva_id]
            if reserva.ativa:
                ativas.append(reserva)
        return ativas

    def _buscar_conflitos(
        self,
        sala_id: str,
        data: date,
        faixa: FaixaHorario,
    ) -> List[Reserva]:
        conflitos = [
            reserva
            for reserva in self._obter_reservas_ativas_sala_data(sala_id, data)
            if reserva.faixa.sobrepoe(faixa)
        ]
        return sorted(conflitos, key=lambda r: (r.hora_inicio, r.hora_fim, r.id))

    def _gerar_reserva_id(self) -> str:
        while True:
            candidato = f"RES-{uuid4().hex[:8].upper()}"
            if candidato not in self._reservas:
                return candidato

    def cadastrar_sala(
        self,
        id: str,
        nome: str,
        capacidade: int,
        horario_abertura: time,
        horario_fechamento: time,
        recursos: Optional[Iterable[str]] = None,
        duracao_minima: Optional[timedelta] = None,
        duracao_maxima: Optional[timedelta] = None,
    ) -> Sala:
        """Cria e registra uma nova sala ou consultório no sistema."""
        sala = Sala(
            id=id,
            nome=nome,
            capacidade=capacidade,
            horario_abertura=horario_abertura,
            horario_fechamento=horario_fechamento,
            recursos=recursos,
            duracao_minima=duracao_minima,
            duracao_maxima=duracao_maxima,
        )
        return self.adicionar_sala(sala)

    def adicionar_sala(self, sala: Sala) -> Sala:
        """Registra uma instância de Sala já construída no sistema."""
        if not isinstance(sala, Sala):
            raise ValidacaoError("sala deve ser uma instância de Sala.")
        if sala.id in self._salas:
            raise SalaJaCadastradaError(f"Já existe uma sala cadastrada com o ID '{sala.id}'.")

        duracao_min, duracao_max = self._limites_duracao_sala(sala)
        if duracao_min > duracao_max:
            raise ValidacaoError(
                f"Limites de duração incompatíveis para a sala '{sala.id}': "
                f"mínima ({_formatar_duracao(duracao_min)}) > máxima ({_formatar_duracao(duracao_max)})."
            )

        self._salas[sala.id] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Retorna a sala correspondente ao identificador informado."""
        chave = _validar_texto_nao_vazio(sala_id, "sala_id")
        sala = self._salas.get(chave)
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala '{chave}' não encontrada.")
        return sala

    def listar_salas(
        self,
        capacidade_minima: Optional[int] = None,
        recursos: Optional[Iterable[str]] = None,
    ) -> List[Sala]:
        """Lista as salas cadastradas filtrando opcionalmente por capacidade e recursos."""
        if capacidade_minima is not None:
            _validar_inteiro_positivo(capacidade_minima, "capacidade_minima")
        recursos_necessarios = Sala._normalizar_recursos(recursos) if recursos is not None else ()

        salas_filtradas: List[Sala] = []
        for sala in self._salas.values():
            if capacidade_minima is not None and sala.capacidade < capacidade_minima:
                continue
            if recursos_necessarios and not sala.possui_recursos(recursos_necessarios):
                continue
            salas_filtradas.append(sala)

        return sorted(salas_filtradas, key=lambda s: s.id)

    def criar_reserva(
        self,
        sala_id: str,
        solicitante: str,
        data: date,
        hora_inicio: time,
        hora_fim: time,
        participantes: Optional[int] = None,
        observacoes: Optional[str] = None,
        reserva_id: Optional[str] = None,
        agora: Optional[datetime] = None,
    ) -> Reserva:
        """Valida regras de negócio, verifica conflitos e registra uma nova reserva."""
        sala = self.obter_sala(sala_id)
        solicitante_limpo = _validar_texto_nao_vazio(solicitante, "solicitante")
        data_validada = _validar_data(data, "data")
        faixa = FaixaHorario(hora_inicio, hora_fim)

        if not sala.esta_no_horario_funcionamento(faixa):
            raise ValidacaoError(
                f"A faixa {faixa} está fora do horário de funcionamento da sala "
                f"'{sala.id}' ({sala.horario_funcionamento})."
            )

        duracao_min, duracao_max = self._limites_duracao_sala(sala)
        if faixa.duracao < duracao_min:
            raise ValidacaoError(
                f"A duração da reserva ({_formatar_duracao(faixa.duracao)}) é inferior "
                f"ao mínimo permitido ({_formatar_duracao(duracao_min)})."
            )
        if faixa.duracao > duracao_max:
            raise ValidacaoError(
                f"A duração da reserva ({_formatar_duracao(faixa.duracao)}) excede "
                f"o máximo permitido ({_formatar_duracao(duracao_max)})."
            )

        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")
            if not sala.comporta(participantes):
                raise ValidacaoError(
                    f"O número de participantes ({participantes}) excede a capacidade "
                    f"da sala '{sala.id}' ({sala.capacidade})."
                )

        momento_atual = self._resolver_momento(agora)
        inicio_reserva = datetime.combine(data_validada, faixa.hora_inicio, tzinfo=self._tzinfo)
        if not self._permitir_reserva_retroativa and inicio_reserva < momento_atual:
            raise ValidacaoError(
                "Não é permitido criar reservas para horários no passado."
            )

        if reserva_id is not None:
            id_final = _validar_texto_nao_vazio(reserva_id, "reserva_id")
            if id_final in self._reservas:
                raise ValidacaoError(f"Já existe uma reserva com o ID '{id_final}'.")
        else:
            id_final = self._gerar_reserva_id()

        conflitos = self._buscar_conflitos(sala.id, data_validada, faixa)
        if conflitos:
            resumo = ", ".join(f"{r.id} ({r.faixa})" for r in conflitos)
            raise ConflitoHorarioError(
                f"Conflito de horário na sala '{sala.id}' em {data_validada.isoformat()} "
                f"para a faixa {faixa}. Reservas conflitantes: {resumo}.",
                conflitos=tuple(conflitos),
            )

        reserva = Reserva(
            id=id_final,
            sala_id=sala.id,
            solicitante=solicitante_limpo,
            data=data_validada,
            hora_inicio=faixa.hora_inicio,
            hora_fim=faixa.hora_fim,
            participantes=participantes,
            observacoes=observacoes,
            criada_em=momento_atual,
            tzinfo=self._tzinfo,
        )
        self._reservas[reserva.id] = reserva
        self._indice_sala_data.setdefault((sala.id, data_validada), []).append(reserva.id)
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Retorna uma reserva pelo seu identificador."""
        chave = _validar_texto_nao_vazio(reserva_id, "reserva_id")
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
    ) -> List[Reserva]:
        """Lista reservas em ordem cronológica, com filtros opcionais."""
        if sala_id is not None:
            sala_id = self.obter_sala(sala_id).id
        if data is not None:
            _validar_data(data, "data")
        if status is not None and not isinstance(status, StatusReserva):
            raise ValidacaoError("status deve ser uma instância de StatusReserva.")
        solicitante_chave = (
            _validar_texto_nao_vazio(solicitante, "solicitante").casefold()
            if solicitante is not None
            else None
        )

        resultado: List[Reserva] = []
        for reserva in self._reservas.values():
            if sala_id is not None and reserva.sala_id != sala_id:
                continue
            if data is not None and reserva.data != data:
                continue
            if status is not None and reserva.status != status:
                continue
            if solicitante_chave is not None and reserva.solicitante.casefold() != solicitante_chave:
                continue
            resultado.append(reserva)

        return sorted(
            resultado,
            key=lambda r: (r.data, r.hora_inicio, r.hora_fim, r.sala_id, r.id),
        )

    def verificar_conflitos(
        self,
        sala_id: str,
        data: date,
        hora_inicio: time,
        hora_fim: time,
    ) -> List[Reserva]:
        """Retorna todas as reservas ativas que conflitam com a faixa informada."""
        sala = self.obter_sala(sala_id)
        data_validada = _validar_data(data, "data")
        faixa = FaixaHorario(hora_inicio, hora_fim)
        return self._buscar_conflitos(sala.id, data_validada, faixa)

    def horario_esta_disponivel(
        self,
        sala_id: str,
        data: date,
        hora_inicio: time,
        hora_fim: time,
    ) -> bool:
        """Verifica se a faixa respeita funcionamento, duração permitida e não possui conflitos."""
        sala = self.obter_sala(sala_id)
        data_validada = _validar_data(data, "data")
        faixa = FaixaHorario(hora_inicio, hora_fim)

        if not sala.esta_no_horario_funcionamento(faixa):
            return False

        duracao_min, duracao_max = self._limites_duracao_sala(sala)
        if not (duracao_min <= faixa.duracao <= duracao_max):
            return False

        return not self._buscar_conflitos(sala.id, data_validada, faixa)

    def cancelar_reserva(
        self,
        reserva_id: str,
        momento_cancelamento: Optional[datetime] = None,
        motivo: Optional[str] = None,
    ) -> RegistroCancelamento:
        """Cancela uma reserva ativa aplicando a política de cancelamento e liberando o horário."""
        reserva = self.obter_reserva(reserva_id)

        if not reserva.ativa:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{reserva.id}' já foi cancelada anteriormente."
            )

        if motivo is not None and not isinstance(motivo, str):
            raise ValidacaoError("'motivo' deve ser uma string ou None.")
        motivo_limpo = motivo.strip() if motivo is not None else None
        motivo_final = motivo_limpo if motivo_limpo else None

        momento = self._resolver_momento(momento_cancelamento)

        if momento >= reserva.fim_dt:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{reserva.id}' já foi encerrada e não pode ser cancelada."
            )
        if momento >= reserva.inicio_dt:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{reserva.id}' já foi iniciada e não pode ser cancelada."
            )

        avaliacao = self._politica_cancelamento.avaliar(reserva, momento)
        if not avaliacao.permitido:
            raise CancelamentoNaoPermitidoError(avaliacao.descricao)

        registro = RegistroCancelamento(
            reserva_id=reserva.id,
            cancelada_em=momento,
            antecedencia=avaliacao.antecedencia,
            tipo_penalidade=avaliacao.tipo_penalidade,
            percentual_penalidade=avaliacao.percentual_penalidade,
            motivo=motivo_final,
            descricao=avaliacao.descricao,
        )
        reserva.marcar_cancelada(registro)
        return registro

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data: date,
        duracao_minima: Optional[timedelta] = None,
    ) -> List[FaixaHorario]:
        """Lista em ordem cronológica todas as faixas livres da sala na data informada."""
        sala = self.obter_sala(sala_id)
        data_validada = _validar_data(data, "data")

        if duracao_minima is None:
            duracao_min, _ = self._limites_duracao_sala(sala)
        else:
            duracao_min = _validar_duracao_positiva(duracao_minima, "duracao_minima")

        reservas_ordenadas = sorted(
            self._obter_reservas_ativas_sala_data(sala.id, data_validada),
            key=lambda r: (r.hora_inicio, r.hora_fim),
        )

        cursor = datetime.combine(data_validada, sala.horario_abertura)
        fim_expediente = datetime.combine(data_validada, sala.horario_fechamento)
        faixas_livres: List[FaixaHorario] = []

        for reserva in reservas_ordenadas:
            inicio_reserva = datetime.combine(data_validada, reserva.hora_inicio)
            fim_reserva = datetime.combine(data_validada, reserva.hora_fim)

            if inicio_reserva > cursor:
                fim_livre = min(inicio_reserva, fim_expediente)
                if fim_livre - cursor >= duracao_min:
                    faixas_livres.append(FaixaHorario(cursor.time(), fim_livre.time()))

            if fim_reserva > cursor:
                cursor = fim_reserva

        if cursor < fim_expediente and (fim_expediente - cursor) >= duracao_min:
            faixas_livres.append(FaixaHorario(cursor.time(), fim_expediente.time()))

        return faixas_livres


def _executar_demonstracao() -> None:
    sistema = SistemaAgendamento(
        duracao_minima=timedelta(minutes=30),
        duracao_maxima=timedelta(hours=4),
    )

    sistema.cadastrar_sala(
        id="CONS-01",
        nome="Consultório 1",
        capacidade=3,
        horario_abertura=time(8, 0),
        horario_fechamento=time(18, 0),
        recursos=["Maca", "Computador", "Ar-condicionado"],
    )
    sistema.cadastrar_sala(
        id="REUN-01",
        nome="Sala de Reuniões Alfa",
        capacidade=10,
        horario_abertura=time(9, 0),
        horario_fechamento=time(17, 0),
        recursos=["Projetor", "Quadro Branco", "Videoconferência"],
    )

    dia = date(2026, 6, 15)

    # 1. Reservas válidas (incluindo reservas imediatamente adjacentes e participantes opcional)
    r1 = sistema.criar_reserva("CONS-01", "Dra. Ana", dia, time(8, 0), time(9, 0), participantes=2)
    r2 = sistema.criar_reserva("CONS-01", "Dr. Bruno", dia, time(9, 0), time(10, 30))
    r3 = sistema.criar_reserva("CONS-01", "Dra. Carla", dia, time(11, 0), time(12, 0), participantes=3)
    r4 = sistema.criar_reserva("CONS-01", "Dr. Diego", dia, time(14, 0), time(16, 0), participantes=1)

    # Validações de horário, duração e capacidade
    for tentativa in (
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(13, 0), time(13, 0)),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(7, 30), time(8, 30)),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(12, 0), time(12, 15)),
        lambda: sistema.criar_reserva("REUN-01", "Teste", dia, time(10, 0), time(15, 0)),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(12, 0), time(13, 0), participantes=5),
    ):
        try:
            tentativa()
            raise AssertionError("Era esperada uma ValidacaoError.")
        except ValidacaoError:
            pass

    # 2. Detecção automática de conflitos
    try:
        sistema.criar_reserva("CONS-01", "Conflito", dia, time(10, 0), time(11, 30))
        raise AssertionError("Era esperada uma ConflitoHorarioError.")
    except ConflitoHorarioError as exc:
        assert len(exc.conflitos) == 2

    # 4. Listagem de horários disponíveis antes dos cancelamentos
    livres_30m = sistema.listar_horarios_disponiveis("CONS-01", dia, timedelta(minutes=30))
    assert livres_30m == [
        FaixaHorario(time(10, 30), time(11, 0)),
        FaixaHorario(time(12, 0), time(14, 0)),
        FaixaHorario(time(16, 0), time(18, 0)),
    ]

    livres_60m = sistema.listar_horarios_disponiveis("CONS-01", dia, timedelta(minutes=60))
    assert livres_60m == [
        FaixaHorario(time(12, 0), time(14, 0)),
        FaixaHorario(time(16, 0), time(18, 0)),
    ]

    # 3. Política de cancelamento nas três faixas + bloqueios de estado
    reg_r1 = sistema.cancelar_reserva(
        r1.id, momento_cancelamento=datetime(2026, 6, 14, 8, 0), motivo="Reagendamento"
    )
    assert reg_r1.tipo_penalidade == TipoPenalidade.SEM_PENALIDADE
    assert reg_r1.percentual_penalidade == 0.0

    reg_r3 = sistema.cancelar_reserva(
        r3.id, momento_cancelamento=datetime(2026, 6, 15, 8, 0)
    )
    assert reg_r3.tipo_penalidade == TipoPenalidade.PENALIDADE_PARCIAL
    assert reg_r3.percentual_penalidade == 50.0

    reg_r4 = sistema.cancelar_reserva(
        r4.id, momento_cancelamento=datetime(2026, 6, 15, 13, 0)
    )
    assert reg_r4.tipo_penalidade == TipoPenalidade.PENALIDADE_INTEGRAL
    assert reg_r4.percentual_penalidade == 100.0

    # Bloqueio de cancelamento de reserva já cancelada, em andamento ou encerrada
    for cancelamento_invalido in (
        lambda: sistema.cancelar_reserva(r1.id, datetime(2026, 6, 14, 9, 0)),
        lambda: sistema.cancelar_reserva(r2.id, datetime(2026, 6, 15, 9, 15)),
        lambda: sistema.cancelar_reserva(r2.id, datetime(2026, 6, 15, 11, 0)),
    ):
        try:
            cancelamento_invalido()
            raise AssertionError("Era esperada uma CancelamentoNaoPermitidoError.")
        except CancelamentoNaoPermitidoError:
            pass

    # Horário cancelado liberado para novo agendamento
    r5 = sistema.criar_reserva("CONS-01", "Dra. Elisa", dia, time(8, 0), time(9, 0), participantes=2)
    assert r5.ativa

    livres_apos_reagendamento = sistema.listar_horarios_disponiveis("CONS-01", dia)
    assert livres_apos_reagendamento == [FaixaHorario(time(10, 30), time(18, 0))]

    # Exemplo de política com bloqueio abaixo do limite mínimo (2 horas)
    sistema_estrito = SistemaAgendamento(
        politica_cancelamento=PoliticaCancelamentoPorAntecedencia(bloquear_abaixo_do_limite=True)
    )
    sistema_estrito.cadastrar_sala("S1", "Consultório Estrito", 2, time(8, 0), time(18, 0))
    r_estrita = sistema_estrito.criar_reserva("S1", "Paciente X", dia, time(15, 0), time(16, 0))
    try:
        sistema_estrito.cancelar_reserva(r_estrita.id, datetime(2026, 6, 15, 14, 0))
        raise AssertionError("Era esperada uma CancelamentoNaoPermitidoError.")
    except CancelamentoNaoPermitidoError:
        assert r_estrita.ativa

    print("Salas cadastradas:", [s.id for s in sistema.listar_salas()])
    print("Reservas ativas em CONS-01:", [str(r.faixa) for r in sistema.listar_reservas("CONS-01", dia, StatusReserva.ATIVA)])
    print("Horários livres em CONS-01:", [str(f) for f in livres_apos_reagendamento])
    print("Penalidades aplicadas:", reg_r1.tipo_penalidade.value, reg_r3.tipo_penalidade.value, reg_r4.tipo_penalidade.value)


if __name__ == "__main__":
    _executar_demonstracao()
