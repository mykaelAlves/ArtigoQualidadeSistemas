from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Iterable, Optional


class AgendamentoError(Exception):
    """Exceção base para erros do sistema de agendamento."""


class ValidacaoAgendamentoError(AgendamentoError, ValueError):
    """Erro de validação de parâmetros ou invariantes de domínio."""


class SalaJaCadastradaError(AgendamentoError):
    """Erro lançado ao tentar cadastrar uma sala com identificador repetido."""


class SalaNaoEncontradaError(AgendamentoError):
    """Erro lançado quando a sala informada não existe no sistema."""


class ReservaNaoEncontradaError(AgendamentoError):
    """Erro lançado quando a reserva informada não existe no sistema."""


class HorarioForaDeFuncionamentoError(ValidacaoAgendamentoError):
    """Erro lançado quando a reserva extrapola o horário de funcionamento da sala."""


class DuracaoInvalidaError(ValidacaoAgendamentoError):
    """Erro lançado quando a duração viola os limites mínimo ou máximo permitidos."""


class CapacidadeExcedidaError(ValidacaoAgendamentoError):
    """Erro lançado quando o número de participantes excede a capacidade da sala."""


class ConflitoHorarioError(AgendamentoError):
    """Erro lançado quando há sobreposição com reservas ativas existentes."""

    def __init__(self, mensagem: str, conflitos: Iterable[Reserva] = ()) -> None:
        super().__init__(mensagem)
        self.conflitos: tuple[Reserva, ...] = tuple(conflitos)


class CancelamentoNaoPermitidoError(AgendamentoError):
    """Erro lançado quando o cancelamento viola o estado da reserva ou a política."""


class StatusReserva(Enum):
    """Estados possíveis de uma reserva no sistema."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class NivelPenalidade(Enum):
    """Níveis de penalidade aplicáveis no cancelamento de uma reserva."""

    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


def _validar_texto_obrigatorio(valor: str, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' deve ser um texto não vazio."
        )
    return valor.strip()


def _validar_inteiro_positivo(valor: int, campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < 1:
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' deve ser um número inteiro positivo."
        )
    return valor


def _validar_data(valor: date, campo: str = "data") -> date:
    if not isinstance(valor, date) or isinstance(valor, datetime):
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' deve ser uma instância de datetime.date."
        )
    return valor


def _validar_time_sem_fuso(valor: time, campo: str) -> time:
    if not isinstance(valor, time):
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' deve ser uma instância de datetime.time."
        )
    if valor.tzinfo is not None:
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' não deve conter fuso horário (tzinfo)."
        )
    return valor


def _validar_datetime_sem_fuso(valor: datetime, campo: str) -> datetime:
    if not isinstance(valor, datetime):
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' deve ser uma instância de datetime.datetime."
        )
    if valor.tzinfo is not None:
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' não deve conter fuso horário (tzinfo)."
        )
    return valor


def _validar_duracao_positiva(valor: timedelta, campo: str) -> timedelta:
    if not isinstance(valor, timedelta) or valor <= timedelta(0):
        raise ValidacaoAgendamentoError(
            f"O campo '{campo}' deve ser uma duração (timedelta) positiva."
        )
    return valor


def _normalizar_recursos(recursos: Iterable[str]) -> tuple[str, ...]:
    if isinstance(recursos, (str, bytes)):
        raise ValidacaoAgendamentoError(
            "O campo 'recursos' deve ser uma coleção de textos, não uma string isolada."
        )
    vistos: dict[str, str] = {}
    for item in recursos:
        recurso = _validar_texto_obrigatorio(item, "recurso")
        chave = recurso.casefold()
        if chave not in vistos:
            vistos[chave] = recurso
    return tuple(vistos.values())


@dataclass(frozen=True, order=True)
class FaixaHorario:
    """Representa um intervalo diário semiaberto [inicio, termino)."""

    inicio: time
    termino: time

    def __post_init__(self) -> None:
        _validar_time_sem_fuso(self.inicio, "inicio")
        _validar_time_sem_fuso(self.termino, "termino")
        if self.inicio >= self.termino:
            raise ValidacaoAgendamentoError(
                "O horário de início deve ser estritamente anterior ao horário de término."
            )

    @property
    def duracao(self) -> timedelta:
        """Retorna a duração total da faixa de horário."""
        return datetime.combine(date.min, self.termino) - datetime.combine(
            date.min, self.inicio
        )

    def contem(self, outra: FaixaHorario) -> bool:
        """Verifica se esta faixa contém integralmente a outra faixa."""
        return self.inicio <= outra.inicio and outra.termino <= self.termino

    def sobrepoe(self, outra: FaixaHorario) -> bool:
        """Verifica se há sobreposição total ou parcial entre duas faixas.

        Faixas imediatamente adjacentes (ex.: 09:00-10:00 e 10:00-11:00)
        não são consideradas conflitantes.
        """
        return self.inicio < outra.termino and outra.inicio < self.termino

    def __str__(self) -> str:
        return f"{self.inicio.strftime('%H:%M')} - {self.termino.strftime('%H:%M')}"


class Sala:
    """Modela uma sala ou consultório disponível para reservas."""

    def __init__(
        self,
        identificador: str,
        nome: str,
        capacidade: int,
        recursos: Iterable[str] = (),
        hora_abertura: time = time(8, 0),
        hora_fechamento: time = time(18, 0),
        duracao_minima: Optional[timedelta] = None,
        duracao_maxima: Optional[timedelta] = None,
    ) -> None:
        self._identificador = _validar_texto_obrigatorio(identificador, "identificador")
        self._nome = _validar_texto_obrigatorio(nome, "nome")
        self._capacidade = _validar_inteiro_positivo(capacidade, "capacidade")
        self._recursos = _normalizar_recursos(recursos)
        self._horario_funcionamento = FaixaHorario(hora_abertura, hora_fechamento)

        if duracao_minima is not None:
            _validar_duracao_positiva(duracao_minima, "duracao_minima")
        if duracao_maxima is not None:
            _validar_duracao_positiva(duracao_maxima, "duracao_maxima")
        if (
            duracao_minima is not None
            and duracao_maxima is not None
            and duracao_maxima < duracao_minima
        ):
            raise DuracaoInvalidaError(
                "A duração máxima da sala não pode ser inferior à duração mínima."
            )

        self._duracao_minima = duracao_minima
        self._duracao_maxima = duracao_maxima

    @property
    def identificador(self) -> str:
        return self._identificador

    @property
    def nome(self) -> str:
        return self._nome

    @property
    def capacidade(self) -> int:
        return self._capacidade

    @property
    def recursos(self) -> tuple[str, ...]:
        return self._recursos

    @property
    def horario_funcionamento(self) -> FaixaHorario:
        return self._horario_funcionamento

    @property
    def hora_abertura(self) -> time:
        return self._horario_funcionamento.inicio

    @property
    def hora_fechamento(self) -> time:
        return self._horario_funcionamento.termino

    @property
    def duracao_funcionamento(self) -> timedelta:
        return self._horario_funcionamento.duracao

    @property
    def duracao_minima(self) -> Optional[timedelta]:
        return self._duracao_minima

    @property
    def duracao_maxima(self) -> Optional[timedelta]:
        return self._duracao_maxima

    def possui_recurso(self, recurso: str) -> bool:
        """Verifica se a sala possui determinado recurso (comparação sem distinção de maiúsculas)."""
        alvo = _validar_texto_obrigatorio(recurso, "recurso").casefold()
        return any(item.casefold() == alvo for item in self._recursos)

    def esta_dentro_do_funcionamento(self, faixa: FaixaHorario) -> bool:
        """Indica se a faixa informada respeita o horário de funcionamento da sala."""
        return self._horario_funcionamento.contem(faixa)

    def comporta_participantes(self, participantes: Optional[int]) -> bool:
        """Indica se a quantidade de participantes cabe na capacidade da sala."""
        if participantes is None:
            return True
        _validar_inteiro_positivo(participantes, "participantes")
        return participantes <= self._capacidade

    def __repr__(self) -> str:
        return (
            f"Sala(identificador={self._identificador!r}, nome={self._nome!r}, "
            f"capacidade={self._capacidade}, funcionamento={str(self._horario_funcionamento)!r})"
        )


@dataclass(frozen=True)
class ResultadoAvaliacaoCancelamento:
    """Resultado da avaliação de uma solicitação de cancelamento pela política vigente."""

    nivel_penalidade: NivelPenalidade
    percentual_penalidade: float
    antecedencia: timedelta
    permitido: bool
    descricao: str


@dataclass(frozen=True)
class RegistroCancelamento:
    """Registro consolidado de um cancelamento efetivado."""

    momento_cancelamento: datetime
    antecedencia: timedelta
    nivel_penalidade: NivelPenalidade
    percentual_penalidade: float
    descricao_politica: str
    motivo: Optional[str] = None


class PoliticaCancelamento(ABC):
    """Interface base para políticas de cancelamento de reservas."""

    @abstractmethod
    def avaliar(
        self, reserva: Reserva, momento_cancelamento: datetime
    ) -> ResultadoAvaliacaoCancelamento:
        """Avalia o impacto e a elegibilidade do cancelamento de uma reserva."""


class PoliticaCancelamentoPorAntecedencia(PoliticaCancelamento):
    """Política baseada na antecedência entre a solicitação e o início da reserva."""

    def __init__(
        self,
        antecedencia_sem_penalidade: timedelta = timedelta(hours=24),
        antecedencia_penalidade_parcial: timedelta = timedelta(hours=2),
        percentual_penalidade_parcial: float = 50.0,
        percentual_penalidade_integral: float = 100.0,
        bloquear_abaixo_do_limite_parcial: bool = False,
    ) -> None:
        _validar_duracao_positiva(
            antecedencia_penalidade_parcial, "antecedencia_penalidade_parcial"
        )
        _validar_duracao_positiva(
            antecedencia_sem_penalidade, "antecedencia_sem_penalidade"
        )
        if antecedencia_sem_penalidade < antecedencia_penalidade_parcial:
            raise ValidacaoAgendamentoError(
                "A antecedência sem penalidade deve ser maior ou igual à antecedência parcial."
            )
        if not (0.0 <= percentual_penalidade_parcial <= 100.0):
            raise ValidacaoAgendamentoError(
                "O percentual de penalidade parcial deve estar entre 0 e 100."
            )
        if not (0.0 <= percentual_penalidade_integral <= 100.0):
            raise ValidacaoAgendamentoError(
                "O percentual de penalidade integral deve estar entre 0 e 100."
            )
        if percentual_penalidade_integral < percentual_penalidade_parcial:
            raise ValidacaoAgendamentoError(
                "A penalidade integral não pode ser menor que a penalidade parcial."
            )

        self.antecedencia_sem_penalidade = antecedencia_sem_penalidade
        self.antecedencia_penalidade_parcial = antecedencia_penalidade_parcial
        self.percentual_penalidade_parcial = float(percentual_penalidade_parcial)
        self.percentual_penalidade_integral = float(percentual_penalidade_integral)
        self.bloquear_abaixo_do_limite_parcial = bool(bloquear_abaixo_do_limite_parcial)

    def avaliar(
        self, reserva: Reserva, momento_cancelamento: datetime
    ) -> ResultadoAvaliacaoCancelamento:
        _validar_datetime_sem_fuso(momento_cancelamento, "momento_cancelamento")
        antecedencia = reserva.inicio - momento_cancelamento

        if antecedencia <= timedelta(0):
            return ResultadoAvaliacaoCancelamento(
                nivel_penalidade=NivelPenalidade.PENALIDADE_INTEGRAL,
                percentual_penalidade=self.percentual_penalidade_integral,
                antecedencia=antecedencia,
                permitido=False,
                descricao="Não é permitido cancelar uma reserva já iniciada ou encerrada.",
            )

        if antecedencia >= self.antecedencia_sem_penalidade:
            return ResultadoAvaliacaoCancelamento(
                nivel_penalidade=NivelPenalidade.SEM_PENALIDADE,
                percentual_penalidade=0.0,
                antecedencia=antecedencia,
                permitido=True,
                descricao="Cancelamento sem penalidade dentro do prazo mínimo integral.",
            )

        if antecedencia >= self.antecedencia_penalidade_parcial:
            return ResultadoAvaliacaoCancelamento(
                nivel_penalidade=NivelPenalidade.PENALIDADE_PARCIAL,
                percentual_penalidade=self.percentual_penalidade_parcial,
                antecedencia=antecedencia,
                permitido=True,
                descricao=(
                    f"Cancelamento com penalidade parcial de "
                    f"{self.percentual_penalidade_parcial:.0f}%."
                ),
            )

        if self.bloquear_abaixo_do_limite_parcial:
            return ResultadoAvaliacaoCancelamento(
                nivel_penalidade=NivelPenalidade.PENALIDADE_INTEGRAL,
                percentual_penalidade=self.percentual_penalidade_integral,
                antecedencia=antecedencia,
                permitido=False,
                descricao=(
                    "Cancelamento bloqueado pela política devido à antecedência "
                    "inferior ao limite mínimo permitido."
                ),
            )

        return ResultadoAvaliacaoCancelamento(
            nivel_penalidade=NivelPenalidade.PENALIDADE_INTEGRAL,
            percentual_penalidade=self.percentual_penalidade_integral,
            antecedencia=antecedencia,
            permitido=True,
            descricao=(
                f"Cancelamento com penalidade integral de "
                f"{self.percentual_penalidade_integral:.0f}%."
            ),
        )


class Reserva:
    """Representa uma reserva de sala ou consulta em uma data e faixa de horário."""

    def __init__(
        self,
        identificador: str,
        sala_id: str,
        solicitante: str,
        data: date,
        faixa_horario: FaixaHorario,
        participantes: Optional[int] = None,
        criada_em: Optional[datetime] = None,
    ) -> None:
        self._identificador = _validar_texto_obrigatorio(identificador, "identificador")
        self._sala_id = _validar_texto_obrigatorio(sala_id, "sala_id")
        self._solicitante = _validar_texto_obrigatorio(solicitante, "solicitante")
        self._data = _validar_data(data, "data")
        if not isinstance(faixa_horario, FaixaHorario):
            raise ValidacaoAgendamentoError(
                "O campo 'faixa_horario' deve ser uma instância de FaixaHorario."
            )
        self._faixa_horario = faixa_horario

        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")
        self._participantes = participantes

        momento_criacao = criada_em if criada_em is not None else datetime.now()
        self._criada_em = _validar_datetime_sem_fuso(momento_criacao, "criada_em")
        self._status = StatusReserva.ATIVA
        self._cancelamento: Optional[RegistroCancelamento] = None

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
    def faixa_horario(self) -> FaixaHorario:
        return self._faixa_horario

    @property
    def hora_inicio(self) -> time:
        return self._faixa_horario.inicio

    @property
    def hora_termino(self) -> time:
        return self._faixa_horario.termino

    @property
    def inicio(self) -> datetime:
        return datetime.combine(self._data, self._faixa_horario.inicio)

    @property
    def termino(self) -> datetime:
        return datetime.combine(self._data, self._faixa_horario.termino)

    @property
    def duracao(self) -> timedelta:
        return self._faixa_horario.duracao

    @property
    def participantes(self) -> Optional[int]:
        return self._participantes

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def ativa(self) -> bool:
        return self._status is StatusReserva.ATIVA

    @property
    def criada_em(self) -> datetime:
        return self._criada_em

    @property
    def cancelamento(self) -> Optional[RegistroCancelamento]:
        return self._cancelamento

    def conflita_com(self, sala_id: str, data: date, faixa: FaixaHorario) -> bool:
        """Indica se esta reserva ativa conflita com a sala, data e faixa informadas."""
        return (
            self.ativa
            and self._sala_id == sala_id
            and self._data == data
            and self._faixa_horario.sobrepoe(faixa)
        )

    def _registrar_cancelamento(self, registro: RegistroCancelamento) -> None:
        if not self.ativa:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{self._identificador}' já foi cancelada anteriormente."
            )
        self._status = StatusReserva.CANCELADA
        self._cancelamento = registro

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._identificador!r}, sala={self._sala_id!r}, "
            f"solicitante={self._solicitante!r}, data={self._data.isoformat()}, "
            f"faixa={str(self._faixa_horario)!r}, status={self._status.value!r})"
        )


class SistemaAgendamento:
    """Coordena o cadastro de salas, criação/cancelamento de reservas e disponibilidade."""

    def __init__(
        self,
        duracao_minima_padrao: timedelta = timedelta(minutes=15),
        duracao_maxima_padrao: Optional[timedelta] = timedelta(hours=4),
        politica_cancelamento: Optional[PoliticaCancelamento] = None,
    ) -> None:
        _validar_duracao_positiva(duracao_minima_padrao, "duracao_minima_padrao")
        if duracao_maxima_padrao is not None:
            _validar_duracao_positiva(duracao_maxima_padrao, "duracao_maxima_padrao")
            if duracao_maxima_padrao < duracao_minima_padrao:
                raise DuracaoInvalidaError(
                    "A duração máxima padrão não pode ser menor que a duração mínima padrão."
                )

        if politica_cancelamento is not None and not isinstance(
            politica_cancelamento, PoliticaCancelamento
        ):
            raise ValidacaoAgendamentoError(
                "A política de cancelamento deve herdar de PoliticaCancelamento."
            )

        self._duracao_minima_padrao = duracao_minima_padrao
        self._duracao_maxima_padrao = duracao_maxima_padrao
        self._politica_cancelamento: PoliticaCancelamento = (
            politica_cancelamento
            if politica_cancelamento is not None
            else PoliticaCancelamentoPorAntecedencia()
        )
        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}
        self._reservas_por_sala_data: dict[tuple[str, date], list[Reserva]] = {}
        self._sequencia_reserva = 0

    def _obter_limites_duracao(
        self, sala: Sala
    ) -> tuple[timedelta, Optional[timedelta]]:
        duracao_min = (
            sala.duracao_minima
            if sala.duracao_minima is not None
            else self._duracao_minima_padrao
        )
        duracao_max = (
            sala.duracao_maxima
            if sala.duracao_maxima is not None
            else self._duracao_maxima_padrao
        )
        return duracao_min, duracao_max

    def cadastrar_sala(self, sala: Sala) -> Sala:
        """Cadastra uma nova sala ou consultório no sistema."""
        if not isinstance(sala, Sala):
            raise ValidacaoAgendamentoError(
                "O parâmetro informado deve ser uma instância de Sala."
            )
        if sala.identificador in self._salas:
            raise SalaJaCadastradaError(
                f"Já existe uma sala cadastrada com o identificador '{sala.identificador}'."
            )

        duracao_min, duracao_max = self._obter_limites_duracao(sala)
        if duracao_max is not None and duracao_max < duracao_min:
            raise DuracaoInvalidaError(
                f"Os limites efetivos de duração para a sala '{sala.identificador}' "
                f"são inconsistentes (mínimo {duracao_min}, máximo {duracao_max})."
            )

        self._salas[sala.identificador] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Retorna a sala correspondente ao identificador informado."""
        chave = _validar_texto_obrigatorio(sala_id, "sala_id")
        sala = self._salas.get(chave)
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala '{chave}' não encontrada.")
        return sala

    def listar_salas(
        self,
        recurso: Optional[str] = None,
        capacidade_minima: Optional[int] = None,
    ) -> list[Sala]:
        """Lista as salas cadastradas, opcionalmente filtradas por recurso e capacidade."""
        if capacidade_minima is not None:
            _validar_inteiro_positivo(capacidade_minima, "capacidade_minima")
        if recurso is not None:
            _validar_texto_obrigatorio(recurso, "recurso")

        resultado = [
            sala
            for sala in self._salas.values()
            if (capacidade_minima is None or sala.capacidade >= capacidade_minima)
            and (recurso is None or sala.possui_recurso(recurso))
        ]
        resultado.sort(key=lambda s: s.identificador)
        return resultado

    def criar_reserva(
        self,
        sala_id: str,
        solicitante: str,
        data: date,
        hora_inicio: time,
        hora_termino: time,
        participantes: Optional[int] = None,
        *,
        criada_em: Optional[datetime] = None,
    ) -> Reserva:
        """Cria e valida uma reserva, impedindo conflitos com reservas ativas."""
        sala = self.obter_sala(sala_id)
        solicitante_limpo = _validar_texto_obrigatorio(solicitante, "solicitante")
        data_validada = _validar_data(data, "data")
        faixa = FaixaHorario(hora_inicio, hora_termino)

        if not sala.esta_dentro_do_funcionamento(faixa):
            raise HorarioForaDeFuncionamentoError(
                f"A faixa {faixa} está fora do horário de funcionamento da sala "
                f"'{sala.identificador}' ({sala.horario_funcionamento})."
            )

        duracao_min, duracao_max = self._obter_limites_duracao(sala)
        if faixa.duracao < duracao_min:
            raise DuracaoInvalidaError(
                f"A duração da reserva ({faixa.duracao}) é inferior ao mínimo "
                f"permitido ({duracao_min})."
            )
        if duracao_max is not None and faixa.duracao > duracao_max:
            raise DuracaoInvalidaError(
                f"A duração da reserva ({faixa.duracao}) excede o máximo "
                f"permitido ({duracao_max})."
            )

        if participantes is not None and not sala.comporta_participantes(participantes):
            raise CapacidadeExcedidaError(
                f"A sala '{sala.identificador}' suporta até {sala.capacidade} "
                f"participante(s), mas foram informados {participantes}."
            )

        chave_indice = (sala.identificador, data_validada)
        reservas_do_dia = self._reservas_por_sala_data.get(chave_indice, [])
        conflitos = sorted(
            (
                reserva
                for reserva in reservas_do_dia
                if reserva.conflita_com(sala.identificador, data_validada, faixa)
            ),
            key=lambda r: (r.hora_inicio, r.hora_termino),
        )
        if conflitos:
            faixas_conflito = ", ".join(str(c.faixa_horario) for c in conflitos)
            raise ConflitoHorarioError(
                f"Conflito de horário na sala '{sala.identificador}' em "
                f"{data_validada.isoformat()} para a faixa {faixa}. "
                f"Reservas conflitantes: {faixas_conflito}.",
                conflitos=conflitos,
            )

        self._sequencia_reserva += 1
        reserva_id = f"RES-{self._sequencia_reserva:04d}"
        reserva = Reserva(
            identificador=reserva_id,
            sala_id=sala.identificador,
            solicitante=solicitante_limpo,
            data=data_validada,
            faixa_horario=faixa,
            participantes=participantes,
            criada_em=criada_em,
        )

        self._reservas[reserva.identificador] = reserva
        self._reservas_por_sala_data.setdefault(chave_indice, []).append(reserva)
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Retorna a reserva correspondente ao identificador informado."""
        chave = _validar_texto_obrigatorio(reserva_id, "reserva_id")
        reserva = self._reservas.get(chave)
        if reserva is None:
            raise ReservaNaoEncontradaError(f"Reserva '{chave}' não encontrada.")
        return reserva

    def cancelar_reserva(
        self,
        reserva_id: str,
        momento_cancelamento: Optional[datetime] = None,
        motivo: Optional[str] = None,
    ) -> RegistroCancelamento:
        """Cancela uma reserva conforme o estado atual e a política de cancelamento."""
        reserva = self.obter_reserva(reserva_id)

        if not reserva.ativa:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{reserva.identificador}' já foi cancelada."
            )

        momento = (
            _validar_datetime_sem_fuso(momento_cancelamento, "momento_cancelamento")
            if momento_cancelamento is not None
            else datetime.now()
        )

        if momento >= reserva.termino:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{reserva.identificador}' já foi encerrada e não pode ser cancelada."
            )
        if momento >= reserva.inicio:
            raise CancelamentoNaoPermitidoError(
                f"A reserva '{reserva.identificador}' já foi iniciada e não pode ser cancelada."
            )

        avaliacao = self._politica_cancelamento.avaliar(reserva, momento)
        if not avaliacao.permitido:
            raise CancelamentoNaoPermitidoError(avaliacao.descricao)

        motivo_limpo: Optional[str] = None
        if motivo is not None:
            if not isinstance(motivo, str):
                raise ValidacaoAgendamentoError("O motivo deve ser uma string.")
            motivo_limpo = motivo.strip() or None

        registro = RegistroCancelamento(
            momento_cancelamento=momento,
            antecedencia=avaliacao.antecedencia,
            nivel_penalidade=avaliacao.nivel_penalidade,
            percentual_penalidade=avaliacao.percentual_penalidade,
            descricao_politica=avaliacao.descricao,
            motivo=motivo_limpo,
        )
        reserva._registrar_cancelamento(registro)
        return registro

    def listar_reservas(
        self,
        *,
        sala_id: Optional[str] = None,
        data: Optional[date] = None,
        apenas_ativas: bool = True,
    ) -> list[Reserva]:
        """Lista reservas filtradas por sala, data e status, em ordem cronológica."""
        sala_filtrada: Optional[str] = None
        if sala_id is not None:
            sala_filtrada = self.obter_sala(sala_id).identificador

        data_filtrada: Optional[date] = None
        if data is not None:
            data_filtrada = _validar_data(data, "data")

        if sala_filtrada is not None and data_filtrada is not None:
            candidatas = self._reservas_por_sala_data.get(
                (sala_filtrada, data_filtrada), []
            )
        else:
            candidatas = list(self._reservas.values())

        resultado = [
            reserva
            for reserva in candidatas
            if (sala_filtrada is None or reserva.sala_id == sala_filtrada)
            and (data_filtrada is None or reserva.data == data_filtrada)
            and (not apenas_ativas or reserva.ativa)
        ]
        resultado.sort(
            key=lambda r: (r.data, r.hora_inicio, r.hora_termino, r.identificador)
        )
        return resultado

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data: date,
        duracao_minima: Optional[timedelta] = None,
    ) -> list[FaixaHorario]:
        """Lista, em ordem cronológica, todas as faixas livres de uma sala na data."""
        sala = self.obter_sala(sala_id)
        data_validada = _validar_data(data, "data")

        if duracao_minima is None:
            duracao_efetiva, _ = self._obter_limites_duracao(sala)
        else:
            duracao_efetiva = _validar_duracao_positiva(
                duracao_minima, "duracao_minima"
            )

        reservas_ativas = self.listar_reservas(
            sala_id=sala.identificador,
            data=data_validada,
            apenas_ativas=True,
        )

        disponiveis: list[FaixaHorario] = []
        cursor = sala.hora_abertura

        for reserva in reservas_ativas:
            if reserva.hora_inicio > cursor:
                faixa_livre = FaixaHorario(cursor, reserva.hora_inicio)
                if faixa_livre.duracao >= duracao_efetiva:
                    disponiveis.append(faixa_livre)
            if reserva.hora_termino > cursor:
                cursor = reserva.hora_termino

        if sala.hora_fechamento > cursor:
            faixa_livre = FaixaHorario(cursor, sala.hora_fechamento)
            if faixa_livre.duracao >= duracao_efetiva:
                disponiveis.append(faixa_livre)

        return disponiveis


if __name__ == "__main__":
    sistema = SistemaAgendamento(
        duracao_minima_padrao=timedelta(minutes=15),
        duracao_maxima_padrao=timedelta(hours=4),
    )

    consultorio = Sala(
        identificador="CONS-01",
        nome="Consultório de Cardiologia",
        capacidade=3,
        recursos=["Estetoscópio", "Eletrocardiógrafo", "Ar-condicionado"],
        hora_abertura=time(8, 0),
        hora_fechamento=time(18, 0),
    )
    sala_reuniao = Sala(
        identificador="REUN-02",
        nome="Sala de Reuniões B",
        capacidade=8,
        recursos=["Projetor", "Quadro Branco"],
        hora_abertura=time(9, 0),
        hora_fechamento=time(17, 0),
        duracao_minima=timedelta(minutes=30),
        duracao_maxima=timedelta(hours=3),
    )
    sistema.cadastrar_sala(consultorio)
    sistema.cadastrar_sala(sala_reuniao)

    dia = date(2026, 12, 10)

    # 1. Criação de reservas válidas (incluindo reservas adjacentes 09:00-10:00 e 10:00-11:30)
    r1 = sistema.criar_reserva("CONS-01", "Dra. Ana", dia, time(9, 0), time(10, 0), 2)
    r2 = sistema.criar_reserva("CONS-01", "Dr. Bruno", dia, time(10, 0), time(11, 30))
    r3 = sistema.criar_reserva("CONS-01", "Dra. Carla", dia, time(14, 0), time(15, 0), 3)
    assert r1.ativa and r2.ativa and r3.ativa

    # 2. Validações de horário, duração, capacidade e conflito
    for chamada in (
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(12, 0), time(12, 0)),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(7, 30), time(8, 30)),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(12, 0), time(12, 10)),
        lambda: sistema.criar_reserva("REUN-02", "Teste", dia, time(10, 0), time(14, 0)),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(12, 0), time(13, 0), 4),
        lambda: sistema.criar_reserva("CONS-01", "Teste", dia, time(9, 30), time(10, 30)),
    ):
        try:
            chamada()
        except AgendamentoError:
            pass
        else:
            raise AssertionError("Era esperada uma exceção de validação/conflito.")

    # 3. Listagem cronológica de horários disponíveis
    livres_padrao = sistema.listar_horarios_disponiveis("CONS-01", dia)
    assert livres_padrao == [
        FaixaHorario(time(8, 0), time(9, 0)),
        FaixaHorario(time(11, 30), time(14, 0)),
        FaixaHorario(time(15, 0), time(18, 0)),
    ]
    livres_2h = sistema.listar_horarios_disponiveis(
        "CONS-01", dia, duracao_minima=timedelta(hours=2)
    )
    assert livres_2h == [
        FaixaHorario(time(11, 30), time(14, 0)),
        FaixaHorario(time(15, 0), time(18, 0)),
    ]

    # 4. Política de cancelamento e liberação do horário
    reg_sem = sistema.cancelar_reserva(
        r1.identificador, momento_cancelamento=datetime(2026, 12, 9, 9, 0)
    )
    assert reg_sem.nivel_penalidade is NivelPenalidade.SEM_PENALIDADE
    assert reg_sem.percentual_penalidade == 0.0

    reg_parcial = sistema.cancelar_reserva(
        r2.identificador, momento_cancelamento=datetime(2026, 12, 10, 4, 0)
    )
    assert reg_parcial.nivel_penalidade is NivelPenalidade.PENALIDADE_PARCIAL
    assert reg_parcial.percentual_penalidade == 50.0

    r4 = sistema.criar_reserva("CONS-01", "Dr. Diego", dia, time(16, 0), time(17, 0))
    reg_integral = sistema.cancelar_reserva(
        r4.identificador, momento_cancelamento=datetime(2026, 12, 10, 15, 0)
    )
    assert reg_integral.nivel_penalidade is NivelPenalidade.PENALIDADE_INTEGRAL
    assert reg_integral.percentual_penalidade == 100.0

    # Bloqueio ao tentar cancelar reserva já cancelada, iniciada ou encerrada
    for momento_invalido, reserva_alvo in (
        (datetime(2026, 12, 9, 10, 0), r1.identificador),
        (datetime(2026, 12, 10, 14, 15), r3.identificador),
        (datetime(2026, 12, 10, 15, 30), r3.identificador),
    ):
        try:
            sistema.cancelar_reserva(reserva_alvo, momento_cancelamento=momento_invalido)
        except CancelamentoNaoPermitidoError:
            pass
        else:
            raise AssertionError("Era esperada exceção de cancelamento não permitido.")

    # Horário cancelado liberado para novo agendamento
    r5 = sistema.criar_reserva("CONS-01", "Dra. Elena", dia, time(9, 0), time(11, 0), 2)
    assert r5.ativa
    assert sistema.listar_horarios_disponiveis("CONS-01", dia) == [
        FaixaHorario(time(8, 0), time(9, 0)),
        FaixaHorario(time(11, 0), time(14, 0)),
        FaixaHorario(time(15, 0), time(18, 0)),
    ]

    # Demonstração com bloqueio abaixo de 2 horas de antecedência
    sistema_restrito = SistemaAgendamento(
        politica_cancelamento=PoliticaCancelamentoPorAntecedencia(
            bloquear_abaixo_do_limite_parcial=True
        )
    )
    sistema_restrito.cadastrar_sala(consultorio)
    r_estrita = sistema_restrito.criar_reserva(
        "CONS-01", "Dr. Fábio", dia, time(15, 0), time(16, 0)
    )
    try:
        sistema_restrito.cancelar_reserva(
            r_estrita.identificador,
            momento_cancelamento=datetime(2026, 12, 10, 13, 30),
        )
    except CancelamentoNaoPermitidoError:
        pass
    else:
        raise AssertionError("Era esperado bloqueio de cancelamento abaixo de 2 horas.")

    print("Horários disponíveis em CONS-01 após agendamentos e cancelamentos:")
    for faixa in sistema.listar_horarios_disponiveis("CONS-01", dia):
        print(f" - {faixa}")
