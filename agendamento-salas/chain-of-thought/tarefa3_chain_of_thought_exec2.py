from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Iterable, Optional
import uuid


class AgendamentoError(Exception):
    """Exceção base para erros do sistema de agendamento."""


class ValidacaoError(AgendamentoError):
    """Erro lançado quando parâmetros de entrada são inválidos."""


class SalaNaoEncontradaError(AgendamentoError):
    """Erro lançado ao referenciar uma sala inexistente."""


class SalaJaExistenteError(AgendamentoError):
    """Erro lançado ao tentar cadastrar uma sala com identificador duplicado."""


class ReservaNaoEncontradaError(AgendamentoError):
    """Erro lançado ao referenciar uma reserva inexistente."""


class RegraNegocioError(AgendamentoError):
    """Exceção base para violações de regras de negócio do domínio."""


class HorarioFuncionamentoError(RegraNegocioError):
    """Erro lançado quando a reserva extrapola o horário da sala."""


class DuracaoInvalidaError(RegraNegocioError):
    """Erro lançado quando a duração da reserva viola os limites permitidos."""


class CapacidadeExcedidaError(RegraNegocioError):
    """Erro lançado quando o número de participantes excede a capacidade da sala."""


class HorarioPassadoError(RegraNegocioError):
    """Erro lançado ao tentar agendar em instante anterior ao momento atual informado."""


class ConflitoReservaError(RegraNegocioError):
    """Erro lançado quando há sobreposição com outra reserva ativa."""


class CancelamentoError(RegraNegocioError):
    """Exceção base para falhas no fluxo de cancelamento."""


class ReservaJaCanceladaError(CancelamentoError):
    """Erro lançado ao tentar cancelar uma reserva já cancelada."""


class ReservaJaIniciadaError(CancelamentoError):
    """Erro lançado ao tentar cancelar uma reserva já iniciada ou encerrada."""


class CancelamentoBloqueadoError(CancelamentoError):
    """Erro lançado quando a política impede o cancelamento por baixa antecedência."""


class StatusReserva(Enum):
    """Estados possíveis de uma reserva."""

    ATIVA = "ativa"
    CANCELADA = "cancelada"


class TipoPenalidadeCancelamento(Enum):
    """Níveis de penalidade aplicáveis no cancelamento de uma reserva."""

    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


def _validar_texto_nao_vazio(valor: str, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"O campo '{campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro_positivo(valor: int, campo: str) -> int:
    if not isinstance(valor, int) or isinstance(valor, bool) or valor <= 0:
        raise ValidacaoError(f"O campo '{campo}' deve ser um inteiro positivo.")
    return valor


def _validar_data(valor: date, campo: str) -> date:
    if not isinstance(valor, date) or isinstance(valor, datetime):
        raise ValidacaoError(f"O campo '{campo}' deve ser uma instância de datetime.date.")
    return valor


def _validar_hora_naive(valor: time, campo: str) -> time:
    if not isinstance(valor, time) or valor.tzinfo is not None:
        raise ValidacaoError(
            f"O campo '{campo}' deve ser uma instância de datetime.time sem fuso horário."
        )
    return valor


def _validar_datetime_naive(valor: datetime, campo: str) -> datetime:
    if not isinstance(valor, datetime) or valor.tzinfo is not None:
        raise ValidacaoError(
            f"O campo '{campo}' deve ser uma instância de datetime.datetime sem fuso horário."
        )
    return valor


@dataclass(frozen=True)
class FaixaHorario:
    """Representa um intervalo semiaberto [inicio, fim) dentro de um mesmo dia."""

    inicio: time
    fim: time

    def __post_init__(self) -> None:
        _validar_hora_naive(self.inicio, "inicio")
        _validar_hora_naive(self.fim, "fim")
        if self.inicio >= self.fim:
            raise ValidacaoError("O horário de início deve ser estritamente anterior ao de término.")

    @property
    def duracao(self) -> timedelta:
        """Retorna a duração total da faixa de horário."""
        return datetime.combine(date.min, self.fim) - datetime.combine(date.min, self.inicio)

    def sobrepoe(self, outra: FaixaHorario) -> bool:
        """Verifica se há sobreposição, permitindo faixas imediatamente adjacentes."""
        return self.inicio < outra.fim and outra.inicio < self.fim

    def contem(self, outra: FaixaHorario) -> bool:
        """Verifica se esta faixa contém integralmente a faixa informada."""
        return self.inicio <= outra.inicio and outra.fim <= self.fim


@dataclass(frozen=True)
class Sala:
    """Entidade que modela uma sala ou consultório disponível para agendamento."""

    id: str
    nome: str
    capacidade: int
    recursos: tuple[str, ...]
    horario_abertura: time
    horario_fechamento: time

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _validar_texto_nao_vazio(self.id, "id"))
        object.__setattr__(self, "nome", _validar_texto_nao_vazio(self.nome, "nome"))
        object.__setattr__(
            self, "capacidade", _validar_inteiro_positivo(self.capacidade, "capacidade")
        )
        _validar_hora_naive(self.horario_abertura, "horario_abertura")
        _validar_hora_naive(self.horario_fechamento, "horario_fechamento")
        if self.horario_abertura >= self.horario_fechamento:
            raise ValidacaoError(
                "O horário de abertura deve ser estritamente anterior ao de fechamento."
            )

        recursos_normalizados: list[str] = []
        vistos: set[str] = set()
        for recurso in self.recursos:
            limpo = _validar_texto_nao_vazio(recurso, "recursos")
            chave = limpo.casefold()
            if chave not in vistos:
                vistos.add(chave)
                recursos_normalizados.append(limpo)
        object.__setattr__(self, "recursos", tuple(recursos_normalizados))

    @property
    def faixa_funcionamento(self) -> FaixaHorario:
        """Retorna a faixa diária de funcionamento da sala."""
        return FaixaHorario(self.horario_abertura, self.horario_fechamento)

    def possui_recursos(self, necessarios: Iterable[str]) -> bool:
        """Verifica se a sala possui todos os recursos solicitados (case-insensitive)."""
        disponiveis = {r.casefold() for r in self.recursos}
        requeridos = {_validar_texto_nao_vazio(r, "recursos_necessarios").casefold() for r in necessarios}
        return requeridos.issubset(disponiveis)


@dataclass(frozen=True)
class PoliticaCancelamento:
    """Define faixas de antecedência e penalidades para cancelamento de reservas."""

    antecedencia_sem_penalidade: timedelta = timedelta(hours=24)
    antecedencia_penalidade_parcial: timedelta = timedelta(hours=2)
    percentual_penalidade_parcial: float = 0.5
    percentual_penalidade_integral: float = 1.0
    bloquear_abaixo_minimo: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.antecedencia_sem_penalidade, timedelta):
            raise ValidacaoError("antecedencia_sem_penalidade deve ser um timedelta.")
        if not isinstance(self.antecedencia_penalidade_parcial, timedelta):
            raise ValidacaoError("antecedencia_penalidade_parcial deve ser um timedelta.")
        if self.antecedencia_penalidade_parcial <= timedelta(0):
            raise ValidacaoError("antecedencia_penalidade_parcial deve ser positiva.")
        if self.antecedencia_sem_penalidade < self.antecedencia_penalidade_parcial:
            raise ValidacaoError(
                "antecedencia_sem_penalidade deve ser maior ou igual a antecedencia_penalidade_parcial."
            )

        for nome, percentual in (
            ("percentual_penalidade_parcial", self.percentual_penalidade_parcial),
            ("percentual_penalidade_integral", self.percentual_penalidade_integral),
        ):
            if (
                not isinstance(percentual, (int, float))
                or isinstance(percentual, bool)
                or not (0.0 <= float(percentual) <= 1.0)
            ):
                raise ValidacaoError(f"{nome} deve estar entre 0.0 e 1.0.")

        if self.percentual_penalidade_parcial > self.percentual_penalidade_integral:
            raise ValidacaoError(
                "percentual_penalidade_parcial não pode exceder percentual_penalidade_integral."
            )

    def avaliar(
        self,
        inicio_reserva: datetime,
        momento_cancelamento: datetime,
    ) -> tuple[TipoPenalidadeCancelamento, float]:
        """Calcula a penalidade aplicável com base na antecedência do cancelamento."""
        _validar_datetime_naive(inicio_reserva, "inicio_reserva")
        _validar_datetime_naive(momento_cancelamento, "momento_cancelamento")

        antecedencia = inicio_reserva - momento_cancelamento
        if antecedencia <= timedelta(0):
            raise ReservaJaIniciadaError(
                "Não é possível cancelar uma reserva já iniciada ou encerrada."
            )

        if antecedencia >= self.antecedencia_sem_penalidade:
            return TipoPenalidadeCancelamento.SEM_PENALIDADE, 0.0

        if antecedencia >= self.antecedencia_penalidade_parcial:
            return (
                TipoPenalidadeCancelamento.PENALIDADE_PARCIAL,
                float(self.percentual_penalidade_parcial),
            )

        if self.bloquear_abaixo_minimo:
            raise CancelamentoBloqueadoError(
                "Cancelamento bloqueado por antecedência inferior ao limite mínimo permitido."
            )

        return (
            TipoPenalidadeCancelamento.PENALIDADE_INTEGRAL,
            float(self.percentual_penalidade_integral),
        )


@dataclass(frozen=True)
class ResultadoCancelamento:
    """Representa o comprovante e os efeitos de um cancelamento efetuado."""

    reserva_id: str
    sala_id: str
    data: date
    horario_liberado: FaixaHorario
    cancelada_em: datetime
    antecedencia: timedelta
    tipo_penalidade: TipoPenalidadeCancelamento
    percentual_penalidade: float


class Reserva:
    """Entidade que representa uma reserva de sala ou consulta em determinada faixa horária."""

    def __init__(
        self,
        id: str,
        sala_id: str,
        solicitante: str,
        data: date,
        hora_inicio: time,
        hora_fim: time,
        participantes: Optional[int] = None,
        criada_em: Optional[datetime] = None,
    ) -> None:
        self._id = _validar_texto_nao_vazio(id, "id")
        self._sala_id = _validar_texto_nao_vazio(sala_id, "sala_id")
        self._solicitante = _validar_texto_nao_vazio(solicitante, "solicitante")
        self._data = _validar_data(data, "data")
        self._faixa = FaixaHorario(hora_inicio, hora_fim)
        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")
        self._participantes = participantes
        self._criada_em = (
            _validar_datetime_naive(criada_em, "criada_em")
            if criada_em is not None
            else datetime.now()
        )
        self._status = StatusReserva.ATIVA
        self._cancelada_em: Optional[datetime] = None
        self._resultado_cancelamento: Optional[ResultadoCancelamento] = None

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
        return self._faixa.inicio

    @property
    def hora_fim(self) -> time:
        return self._faixa.fim

    @property
    def faixa(self) -> FaixaHorario:
        return self._faixa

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
    def esta_ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    @property
    def cancelada_em(self) -> Optional[datetime]:
        return self._cancelada_em

    @property
    def resultado_cancelamento(self) -> Optional[ResultadoCancelamento]:
        return self._resultado_cancelamento

    @property
    def inicio_datetime(self) -> datetime:
        return datetime.combine(self._data, self._faixa.inicio)

    @property
    def fim_datetime(self) -> datetime:
        return datetime.combine(self._data, self._faixa.fim)

    def registrar_cancelamento(self, resultado: ResultadoCancelamento) -> None:
        """Transiciona a reserva ativa para o estado CANCELADA."""
        if not self.esta_ativa:
            raise ReservaJaCanceladaError(f"A reserva '{self._id}' já se encontra cancelada.")
        self._status = StatusReserva.CANCELADA
        self._cancelada_em = resultado.cancelada_em
        self._resultado_cancelamento = resultado

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._id!r}, sala_id={self._sala_id!r}, "
            f"solicitante={self._solicitante!r}, data={self._data.isoformat()}, "
            f"inicio={self.hora_inicio.isoformat()}, fim={self.hora_fim.isoformat()}, "
            f"status={self._status.value!r})"
        )


class SistemaAgendamento:
    """Serviço principal responsável pelo cadastro de salas, reservas e consultas de agenda."""

    def __init__(
        self,
        duracao_minima: timedelta = timedelta(minutes=15),
        duracao_maxima: timedelta = timedelta(hours=8),
        politica_cancelamento: Optional[PoliticaCancelamento] = None,
    ) -> None:
        if not isinstance(duracao_minima, timedelta) or duracao_minima <= timedelta(0):
            raise ValidacaoError("duracao_minima deve ser um timedelta positivo.")
        if not isinstance(duracao_maxima, timedelta) or duracao_maxima < duracao_minima:
            raise ValidacaoError("duracao_maxima deve ser maior ou igual a duracao_minima.")

        self._duracao_minima = duracao_minima
        self._duracao_maxima = duracao_maxima
        self._politica_cancelamento = politica_cancelamento or PoliticaCancelamento()
        self._salas: dict[str, Sala] = {}
        self._reservas: dict[str, Reserva] = {}

    @property
    def duracao_minima(self) -> timedelta:
        return self._duracao_minima

    @property
    def duracao_maxima(self) -> timedelta:
        return self._duracao_maxima

    @property
    def politica_cancelamento(self) -> PoliticaCancelamento:
        return self._politica_cancelamento

    def cadastrar_sala(
        self,
        sala_id: str,
        nome: str,
        capacidade: int,
        horario_abertura: time,
        horario_fechamento: time,
        recursos: Iterable[str] = (),
    ) -> Sala:
        """Cadastra uma nova sala ou consultório no sistema."""
        id_limpo = _validar_texto_nao_vazio(sala_id, "sala_id")
        if id_limpo in self._salas:
            raise SalaJaExistenteError(f"Já existe uma sala cadastrada com o id '{id_limpo}'.")

        sala = Sala(
            id=id_limpo,
            nome=nome,
            capacidade=capacidade,
            recursos=tuple(recursos),
            horario_abertura=horario_abertura,
            horario_fechamento=horario_fechamento,
        )
        self._salas[sala.id] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Obtém uma sala cadastrada pelo seu identificador."""
        return self._validar_e_obter_sala(sala_id)

    def listar_salas(
        self,
        capacidade_minima: Optional[int] = None,
        recursos_necessarios: Optional[Iterable[str]] = None,
    ) -> list[Sala]:
        """Lista as salas cadastradas aplicando filtros opcionais de capacidade e recursos."""
        if capacidade_minima is not None:
            _validar_inteiro_positivo(capacidade_minima, "capacidade_minima")
        recursos_lista = list(recursos_necessarios) if recursos_necessarios is not None else []

        resultado: list[Sala] = []
        for sala in self._salas.values():
            if capacidade_minima is not None and sala.capacidade < capacidade_minima:
                continue
            if recursos_lista and not sala.possui_recursos(recursos_lista):
                continue
            resultado.append(sala)

        return sorted(resultado, key=lambda s: s.id)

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
        """Cria uma nova reserva validando regras de funcionamento, capacidade e conflitos."""
        sala = self._validar_e_obter_sala(sala_id)
        solicitante_limpo = _validar_texto_nao_vazio(solicitante, "solicitante")
        data_validada = _validar_data(data, "data")
        faixa = FaixaHorario(hora_inicio, hora_fim)

        if participantes is not None:
            _validar_inteiro_positivo(participantes, "participantes")

        momento_atual = (
            _validar_datetime_naive(agora, "agora") if agora is not None else datetime.now()
        )
        if agora is not None and datetime.combine(data_validada, faixa.inicio) < momento_atual:
            raise HorarioPassadoError(
                "Não é permitido criar reserva para horário anterior ao instante atual informado."
            )

        self._validar_regras_reserva(sala, faixa, participantes)
        self._verificar_conflitos(sala.id, data_validada, faixa)

        reserva = Reserva(
            id=self._gerar_id_reserva(),
            sala_id=sala.id,
            solicitante=solicitante_limpo,
            data=data_validada,
            hora_inicio=faixa.inicio,
            hora_fim=faixa.fim,
            participantes=participantes,
            criada_em=momento_atual,
        )
        self._reservas[reserva.id] = reserva
        return reserva

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Obtém uma reserva pelo identificador."""
        id_limpo = _validar_texto_nao_vazio(reserva_id, "reserva_id")
        reserva = self._reservas.get(id_limpo)
        if reserva is None:
            raise ReservaNaoEncontradaError(f"Reserva '{id_limpo}' não encontrada.")
        return reserva

    def listar_reservas(
        self,
        sala_id: Optional[str] = None,
        data: Optional[date] = None,
        apenas_ativas: bool = False,
    ) -> list[Reserva]:
        """Lista reservas ordenadas cronologicamente com filtros opcionais."""
        if sala_id is not None:
            self._validar_e_obter_sala(sala_id)
        if data is not None:
            _validar_data(data, "data")

        filtradas = [
            reserva
            for reserva in self._reservas.values()
            if (sala_id is None or reserva.sala_id == sala_id)
            and (data is None or reserva.data == data)
            and (not apenas_ativas or reserva.esta_ativa)
        ]
        return sorted(filtradas, key=lambda r: (r.data, r.hora_inicio, r.hora_fim, r.id))

    def cancelar_reserva(
        self,
        reserva_id: str,
        agora: Optional[datetime] = None,
    ) -> ResultadoCancelamento:
        """Cancela uma reserva ativa aplicando a política de antecedência e liberando o horário."""
        reserva = self.obter_reserva(reserva_id)
        if not reserva.esta_ativa:
            raise ReservaJaCanceladaError(f"A reserva '{reserva.id}' já foi cancelada.")

        momento = _validar_datetime_naive(agora, "agora") if agora is not None else datetime.now()
        if momento >= reserva.fim_datetime:
            raise ReservaJaIniciadaError(
                f"A reserva '{reserva.id}' já foi encerrada e não pode ser cancelada."
            )
        if momento >= reserva.inicio_datetime:
            raise ReservaJaIniciadaError(
                f"A reserva '{reserva.id}' já foi iniciada e não pode ser cancelada."
            )

        tipo_penalidade, percentual = self._politica_cancelamento.avaliar(
            inicio_reserva=reserva.inicio_datetime,
            momento_cancelamento=momento,
        )

        resultado = ResultadoCancelamento(
            reserva_id=reserva.id,
            sala_id=reserva.sala_id,
            data=reserva.data,
            horario_liberado=reserva.faixa,
            cancelada_em=momento,
            antecedencia=reserva.inicio_datetime - momento,
            tipo_penalidade=tipo_penalidade,
            percentual_penalidade=percentual,
        )
        reserva.registrar_cancelamento(resultado)
        return resultado

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data: date,
        duracao_minima: Optional[timedelta] = None,
    ) -> list[FaixaHorario]:
        """Lista cronologicamente as faixas livres de uma sala considerando a duração mínima."""
        sala = self._validar_e_obter_sala(sala_id)
        data_validada = _validar_data(data, "data")
        min_duracao = self._duracao_minima if duracao_minima is None else duracao_minima
        if not isinstance(min_duracao, timedelta) or min_duracao <= timedelta(0):
            raise ValidacaoError("duracao_minima deve ser um timedelta positivo.")

        reservas_ativas = self._obter_reservas_ativas_ordenadas(sala.id, data_validada)
        disponiveis: list[FaixaHorario] = []
        cursor = sala.horario_abertura

        for reserva in reservas_ativas:
            if reserva.hora_inicio > cursor:
                limite_fim = min(reserva.hora_inicio, sala.horario_fechamento)
                if limite_fim > cursor:
                    faixa_livre = FaixaHorario(cursor, limite_fim)
                    if faixa_livre.duracao >= min_duracao:
                        disponiveis.append(faixa_livre)
            cursor = max(cursor, reserva.hora_fim)

        if cursor < sala.horario_fechamento:
            faixa_final = FaixaHorario(cursor, sala.horario_fechamento)
            if faixa_final.duracao >= min_duracao:
                disponiveis.append(faixa_final)

        return disponiveis

    def _validar_e_obter_sala(self, sala_id: str) -> Sala:
        id_limpo = _validar_texto_nao_vazio(sala_id, "sala_id")
        sala = self._salas.get(id_limpo)
        if sala is None:
            raise SalaNaoEncontradaError(f"Sala '{id_limpo}' não encontrada.")
        return sala

    def _validar_regras_reserva(
        self,
        sala: Sala,
        faixa: FaixaHorario,
        participantes: Optional[int],
    ) -> None:
        if not sala.faixa_funcionamento.contem(faixa):
            raise HorarioFuncionamentoError(
                f"Horário {faixa.inicio.strftime('%H:%M')}-{faixa.fim.strftime('%H:%M')} "
                f"fora do funcionamento da sala '{sala.id}' "
                f"({sala.horario_abertura.strftime('%H:%M')}-{sala.horario_fechamento.strftime('%H:%M')})."
            )

        if faixa.duracao < self._duracao_minima or faixa.duracao > self._duracao_maxima:
            raise DuracaoInvalidaError(
                f"A duração da reserva ({faixa.duracao}) deve estar entre "
                f"{self._duracao_minima} e {self._duracao_maxima}."
            )

        if participantes is not None and participantes > sala.capacidade:
            raise CapacidadeExcedidaError(
                f"Número de participantes ({participantes}) excede a capacidade da sala "
                f"'{sala.id}' ({sala.capacidade})."
            )

    def _obter_reservas_ativas_ordenadas(self, sala_id: str, data: date) -> list[Reserva]:
        ativas = [
            reserva
            for reserva in self._reservas.values()
            if reserva.sala_id == sala_id and reserva.data == data and reserva.esta_ativa
        ]
        return sorted(ativas, key=lambda r: (r.hora_inicio, r.hora_fim))

    def _verificar_conflitos(self, sala_id: str, data: date, faixa: FaixaHorario) -> None:
        for existente in self._obter_reservas_ativas_ordenadas(sala_id, data):
            if existente.faixa.sobrepoe(faixa):
                raise ConflitoReservaError(
                    f"Conflito detectado com a reserva '{existente.id}' "
                    f"({existente.hora_inicio.strftime('%H:%M')}-"
                    f"{existente.hora_fim.strftime('%H:%M')})."
                )

    def _gerar_id_reserva(self) -> str:
        return f"res-{uuid.uuid4().hex[:12]}"


if __name__ == "__main__":
    sistema = SistemaAgendamento(
        duracao_minima=timedelta(minutes=30),
        duracao_maxima=timedelta(hours=4),
    )

    sistema.cadastrar_sala(
        sala_id="cons-01",
        nome="Consultório 1",
        capacidade=4,
        horario_abertura=time(8, 0),
        horario_fechamento=time(18, 0),
        recursos=("Maca", "Computador", "Ar-condicionado"),
    )

    dia = date(2026, 12, 10)
    r1 = sistema.criar_reserva("cons-01", "Dra. Ana", dia, time(9, 0), time(10, 0), participantes=2)
    r2 = sistema.criar_reserva("cons-01", "Dr. Bruno", dia, time(10, 0), time(11, 30))

    # Tentativa de sobreposição parcial deve falhar
    try:
        sistema.criar_reserva("cons-01", "Dr. Carlos", dia, time(9, 30), time(10, 30))
        raise AssertionError("Conflito deveria ter sido bloqueado.")
    except ConflitoReservaError:
        pass

    # Cancelamento com 5 horas de antecedência (penalidade parcial) e liberação do horário
    res_cancel = sistema.cancelar_reserva(r1.id, agora=datetime(2026, 12, 10, 4, 0))
    assert res_cancel.tipo_penalidade == TipoPenalidadeCancelamento.PENALIDADE_PARCIAL
    assert res_cancel.percentual_penalidade == 0.5

    # Horário liberado pode ser reagendado normalmente
    r3 = sistema.criar_reserva("cons-01", "Dra. Clara", dia, time(9, 0), time(10, 0), participantes=3)
    assert r3.esta_ativa and r2.esta_ativa

    # Listagem cronológica de faixas disponíveis com duração mínima de 1 hora
    livres = sistema.listar_horarios_disponiveis("cons-01", dia, duracao_minima=timedelta(hours=1))
    assert livres == [
        FaixaHorario(time(8, 0), time(9, 0)),
        FaixaHorario(time(11, 30), time(18, 0)),
    ]
    print("Faixas livres disponíveis:", livres)
