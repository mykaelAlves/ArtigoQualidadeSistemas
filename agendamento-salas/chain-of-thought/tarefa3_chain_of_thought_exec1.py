from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import Enum
from typing import Callable, Dict, FrozenSet, Iterable, List, Optional, Tuple
import uuid


# ============================================================================
# Exceções de Domínio
# ============================================================================


class ErroAgendamento(Exception):
    """Exceção base para erros do sistema de agendamento."""


class ErroValidacao(ErroAgendamento):
    """Lançada quando parâmetros de entrada violam invariantes básicas."""


class ErroSalaJaCadastrada(ErroAgendamento):
    """Lançada ao tentar cadastrar uma sala com identificador já existente."""


class ErroSalaNaoEncontrada(ErroAgendamento):
    """Lançada quando uma sala solicitada não está cadastrada."""


class ErroReservaNaoEncontrada(ErroAgendamento):
    """Lançada quando uma reserva solicitada não existe."""


class ErroCapacidadeExcedida(ErroAgendamento):
    """Lançada quando o número de participantes excede a capacidade da sala."""


class ErroForaHorarioFuncionamento(ErroAgendamento):
    """Lançada quando a faixa solicitada extrapola o funcionamento da sala."""


class ErroDuracaoInvalida(ErroAgendamento):
    """Lançada quando a duração da reserva viola os limites mínimo ou máximo."""


class ErroConflitoHorario(ErroAgendamento):
    """Lançada quando há sobreposição com outra reserva ativa na mesma sala e data."""


class ErroCancelamentoNaoPermitido(ErroAgendamento):
    """Lançada quando o cancelamento viola o estado da reserva ou a política vigente."""


# ============================================================================
# Enumerações
# ============================================================================


class StatusReserva(str, Enum):
    ATIVA = "ativa"
    CANCELADA = "cancelada"


class NivelPenalidade(str, Enum):
    SEM_PENALIDADE = "sem_penalidade"
    PENALIDADE_PARCIAL = "penalidade_parcial"
    PENALIDADE_INTEGRAL = "penalidade_integral"


# ============================================================================
# Funções Auxiliares de Validação
# ============================================================================


def _validar_texto_nao_vazio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ErroValidacao(f"O campo '{nome_campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro_positivo(valor: int, nome_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ErroValidacao(f"O campo '{nome_campo}' deve ser um inteiro positivo.")
    return valor


def _validar_data(valor: date, nome_campo: str = "data") -> date:
    if isinstance(valor, datetime) or not isinstance(valor, date):
        raise ErroValidacao(
            f"O campo '{nome_campo}' deve ser uma instância de date (sem componente de hora)."
        )
    return valor


def _validar_time_naive(valor: time, nome_campo: str) -> time:
    if not isinstance(valor, time) or valor.tzinfo is not None:
        raise ErroValidacao(
            f"O campo '{nome_campo}' deve ser um objeto time válido sem fuso horário (naive)."
        )
    return valor


def _validar_datetime_naive(valor: datetime, nome_campo: str) -> datetime:
    if not isinstance(valor, datetime) or valor.tzinfo is not None:
        raise ErroValidacao(
            f"O campo '{nome_campo}' deve ser um datetime válido sem fuso horário (naive)."
        )
    return valor


def _validar_duracao_positiva(valor: timedelta, nome_campo: str) -> timedelta:
    if not isinstance(valor, timedelta) or valor <= timedelta(0):
        raise ErroValidacao(f"O campo '{nome_campo}' deve ser um timedelta positivo.")
    return valor


def _formatar_hora(valor: time) -> str:
    precisao = "seconds" if (valor.second or valor.microsecond) else "minutes"
    return valor.isoformat(timespec=precisao)


# ============================================================================
# Objetos de Valor, Políticas e Entidades
# ============================================================================


@dataclass(frozen=True)
class FaixaHorario:
    """Representa um intervalo diário semiaberto [inicio, fim)."""

    inicio: time
    fim: time

    def __post_init__(self) -> None:
        inicio = _validar_time_naive(self.inicio, "inicio")
        fim = _validar_time_naive(self.fim, "fim")
        if inicio >= fim:
            raise ErroValidacao(
                f"O horário de início ({_formatar_hora(inicio)}) deve ser anterior "
                f"ao horário de término ({_formatar_hora(fim)})."
            )

    @property
    def duracao(self) -> timedelta:
        return datetime.combine(date.min, self.fim) - datetime.combine(date.min, self.inicio)

    def sobrepoe(self, outra: FaixaHorario) -> bool:
        """Retorna True se houver interseção não nula; faixas adjacentes retornam False."""
        if not isinstance(outra, FaixaHorario):
            raise ErroValidacao("A comparação de conflito requer outra FaixaHorario.")
        return self.inicio < outra.fim and outra.inicio < self.fim

    def contem(self, outra: FaixaHorario) -> bool:
        """Retorna True se esta faixa contiver integralmente a outra faixa."""
        if not isinstance(outra, FaixaHorario):
            raise ErroValidacao("A verificação de contenção requer outra FaixaHorario.")
        return self.inicio <= outra.inicio and outra.fim <= self.fim

    def __str__(self) -> str:
        return f"{_formatar_hora(self.inicio)} - {_formatar_hora(self.fim)}"


@dataclass(frozen=True)
class Sala:
    """Modela uma sala ou consultório disponível para agendamento."""

    sala_id: str
    nome: str
    capacidade: int
    horario_funcionamento: FaixaHorario
    recursos: FrozenSet[str] = field(default_factory=frozenset)
    duracao_minima: Optional[timedelta] = None
    duracao_maxima: Optional[timedelta] = None

    def __post_init__(self) -> None:
        sala_id = _validar_texto_nao_vazio(self.sala_id, "sala_id")
        nome = _validar_texto_nao_vazio(self.nome, "nome")
        capacidade = _validar_inteiro_positivo(self.capacidade, "capacidade")

        if not isinstance(self.horario_funcionamento, FaixaHorario):
            raise ErroValidacao("O campo 'horario_funcionamento' deve ser uma FaixaHorario.")

        if isinstance(self.recursos, (str, bytes)) or not isinstance(self.recursos, Iterable):
            raise ErroValidacao("O campo 'recursos' deve ser um iterável de strings.")
        recursos_normalizados = frozenset(
            _validar_texto_nao_vazio(recurso, "recurso") for recurso in self.recursos
        )

        if self.duracao_minima is not None:
            _validar_duracao_positiva(self.duracao_minima, "duracao_minima")
        if self.duracao_maxima is not None:
            _validar_duracao_positiva(self.duracao_maxima, "duracao_maxima")
        if (
            self.duracao_minima is not None
            and self.duracao_maxima is not None
            and self.duracao_minima > self.duracao_maxima
        ):
            raise ErroValidacao("A duração mínima da sala não pode exceder a duração máxima.")

        object.__setattr__(self, "sala_id", sala_id)
        object.__setattr__(self, "nome", nome)
        object.__setattr__(self, "capacidade", capacidade)
        object.__setattr__(self, "recursos", recursos_normalizados)

    @property
    def hora_abertura(self) -> time:
        return self.horario_funcionamento.inicio

    @property
    def hora_fechamento(self) -> time:
        return self.horario_funcionamento.fim

    def possui_recurso(self, recurso: str) -> bool:
        recurso_validado = _validar_texto_nao_vazio(recurso, "recurso")
        return recurso_validado in self.recursos

    def suporta_participantes(self, participantes: int) -> bool:
        total = _validar_inteiro_positivo(participantes, "participantes")
        return total <= self.capacidade

    def esta_no_funcionamento(self, faixa: FaixaHorario) -> bool:
        return self.horario_funcionamento.contem(faixa)


@dataclass(frozen=True)
class ComprovanteCancelamento:
    """Registro detalhado do resultado de um cancelamento."""

    reserva_id: str
    cancelada_em: datetime
    antecedencia: timedelta
    nivel_penalidade: NivelPenalidade
    percentual_penalidade: float
    horario_liberado: bool = True


@dataclass(frozen=True)
class PoliticaCancelamento:
    """Define faixas de antecedência e penalidades aplicáveis ao cancelamento."""

    antecedencia_sem_penalidade: timedelta = timedelta(hours=24)
    antecedencia_penalidade_parcial: timedelta = timedelta(hours=2)
    percentual_penalidade_parcial: float = 0.5
    percentual_penalidade_integral: float = 1.0
    bloquear_abaixo_antecedencia_minima: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.antecedencia_sem_penalidade, timedelta):
            raise ErroValidacao("'antecedencia_sem_penalidade' deve ser um timedelta.")
        if not isinstance(self.antecedencia_penalidade_parcial, timedelta):
            raise ErroValidacao("'antecedencia_penalidade_parcial' deve ser um timedelta.")
        if self.antecedencia_penalidade_parcial < timedelta(0):
            raise ErroValidacao("'antecedencia_penalidade_parcial' não pode ser negativa.")
        if self.antecedencia_sem_penalidade < self.antecedencia_penalidade_parcial:
            raise ErroValidacao(
                "'antecedencia_sem_penalidade' deve ser maior ou igual a "
                "'antecedencia_penalidade_parcial'."
            )

        for nome_pct in ("percentual_penalidade_parcial", "percentual_penalidade_integral"):
            valor = getattr(self, nome_pct)
            if isinstance(valor, bool) or not isinstance(valor, (int, float)):
                raise ErroValidacao(f"'{nome_pct}' deve ser um número entre 0.0 e 1.0.")
            valor_float = float(valor)
            if not (0.0 <= valor_float <= 1.0):
                raise ErroValidacao(f"'{nome_pct}' deve estar entre 0.0 e 1.0.")
            object.__setattr__(self, nome_pct, valor_float)

        if self.percentual_penalidade_parcial > self.percentual_penalidade_integral:
            raise ErroValidacao(
                "'percentual_penalidade_parcial' não pode exceder 'percentual_penalidade_integral'."
            )

    def avaliar(
        self,
        inicio_reserva: datetime,
        momento_cancelamento: datetime,
    ) -> Tuple[NivelPenalidade, float, timedelta]:
        """Avalia a penalidade de cancelamento ou bloqueia se inválido pela política."""
        inicio = _validar_datetime_naive(inicio_reserva, "inicio_reserva")
        momento = _validar_datetime_naive(momento_cancelamento, "momento_cancelamento")

        if momento >= inicio:
            raise ErroCancelamentoNaoPermitido(
                "Não é possível cancelar uma reserva já iniciada ou encerrada."
            )

        antecedencia = inicio - momento
        if antecedencia >= self.antecedencia_sem_penalidade:
            return NivelPenalidade.SEM_PENALIDADE, 0.0, antecedencia
        if antecedencia >= self.antecedencia_penalidade_parcial:
            return NivelPenalidade.PENALIDADE_PARCIAL, self.percentual_penalidade_parcial, antecedencia

        if self.bloquear_abaixo_antecedencia_minima:
            raise ErroCancelamentoNaoPermitido(
                "Cancelamento bloqueado: antecedência inferior ao limite mínimo permitido."
            )
        return NivelPenalidade.PENALIDADE_INTEGRAL, self.percentual_penalidade_integral, antecedencia


@dataclass
class Reserva:
    """Representa uma reserva de sala/consulta em uma data e faixa de horário."""

    reserva_id: str
    sala_id: str
    solicitante: str
    data: date
    faixa_horario: FaixaHorario
    participantes: Optional[int] = None
    criada_em: datetime = field(default_factory=datetime.now)
    _status: StatusReserva = field(default=StatusReserva.ATIVA, init=False)
    _cancelamento: Optional[ComprovanteCancelamento] = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.reserva_id = _validar_texto_nao_vazio(self.reserva_id, "reserva_id")
        self.sala_id = _validar_texto_nao_vazio(self.sala_id, "sala_id")
        self.solicitante = _validar_texto_nao_vazio(self.solicitante, "solicitante")
        self.data = _validar_data(self.data, "data")
        if not isinstance(self.faixa_horario, FaixaHorario):
            raise ErroValidacao("O campo 'faixa_horario' deve ser uma FaixaHorario.")
        if self.participantes is not None:
            self.participantes = _validar_inteiro_positivo(self.participantes, "participantes")
        self.criada_em = _validar_datetime_naive(self.criada_em, "criada_em")

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def cancelamento(self) -> Optional[ComprovanteCancelamento]:
        return self._cancelamento

    @property
    def ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    @property
    def hora_inicio(self) -> time:
        return self.faixa_horario.inicio

    @property
    def hora_fim(self) -> time:
        return self.faixa_horario.fim

    @property
    def duracao(self) -> timedelta:
        return self.faixa_horario.duracao

    @property
    def inicio_datetime(self) -> datetime:
        return datetime.combine(self.data, self.faixa_horario.inicio)

    @property
    def fim_datetime(self) -> datetime:
        return datetime.combine(self.data, self.faixa_horario.fim)

    def marcar_cancelada(self, comprovante: ComprovanteCancelamento) -> None:
        if self._status != StatusReserva.ATIVA:
            raise ErroCancelamentoNaoPermitido(
                f"A reserva '{self.reserva_id}' já está cancelada."
            )
        if not isinstance(comprovante, ComprovanteCancelamento) or comprovante.reserva_id != self.reserva_id:
            raise ErroValidacao("Comprovante de cancelamento inválido para a reserva.")
        self._status = StatusReserva.CANCELADA
        self._cancelamento = comprovante


# ============================================================================
# Serviço Principal de Agendamento
# ============================================================================


class SistemaAgendamento:
    """Gerencia o cadastro de salas, criação/cancelamento de reservas e disponibilidade."""

    def __init__(
        self,
        duracao_minima_padrao: timedelta = timedelta(minutes=15),
        duracao_maxima_padrao: Optional[timedelta] = timedelta(hours=8),
        politica_cancelamento: Optional[PoliticaCancelamento] = None,
        relogio: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._duracao_minima_padrao = _validar_duracao_positiva(
            duracao_minima_padrao, "duracao_minima_padrao"
        )
        if duracao_maxima_padrao is not None:
            _validar_duracao_positiva(duracao_maxima_padrao, "duracao_maxima_padrao")
            if self._duracao_minima_padrao > duracao_maxima_padrao:
                raise ErroValidacao(
                    "'duracao_minima_padrao' não pode exceder 'duracao_maxima_padrao'."
                )
        self._duracao_maxima_padrao = duracao_maxima_padrao

        if politica_cancelamento is None:
            self._politica_cancelamento = PoliticaCancelamento()
        elif isinstance(politica_cancelamento, PoliticaCancelamento):
            self._politica_cancelamento = politica_cancelamento
        else:
            raise ErroValidacao("'politica_cancelamento' deve ser uma instância de PoliticaCancelamento.")

        if relogio is None:
            self._relogio: Callable[[], datetime] = datetime.now
        elif callable(relogio):
            self._relogio = relogio
        else:
            raise ErroValidacao("'relogio' deve ser um objeto chamável que retorna datetime.")

        self._salas: Dict[str, Sala] = {}
        self._reservas: Dict[str, Reserva] = {}
        self._reservas_por_sala_data: Dict[Tuple[str, date], List[str]] = {}

    # ------------------------------------------------------------------------
    # Gestão de Salas
    # ------------------------------------------------------------------------

    def cadastrar_sala(
        self,
        sala_id: str,
        nome: str,
        capacidade: int,
        hora_abertura: time,
        hora_fechamento: time,
        recursos: Optional[Iterable[str]] = None,
        duracao_minima: Optional[timedelta] = None,
        duracao_maxima: Optional[timedelta] = None,
    ) -> Sala:
        """Cadastra uma nova sala ou consultório no sistema."""
        horario_funcionamento = FaixaHorario(hora_abertura, hora_fechamento)
        recursos_finais: Iterable[str] = frozenset() if recursos is None else recursos
        sala = Sala(
            sala_id=sala_id,
            nome=nome,
            capacidade=capacidade,
            horario_funcionamento=horario_funcionamento,
            recursos=frozenset() if isinstance(recursos_finais, frozenset) else recursos_finais,  # type: ignore[arg-type]
            duracao_minima=duracao_minima,
            duracao_maxima=duracao_maxima,
        )
        return self.registrar_sala(sala)

    def registrar_sala(self, sala: Sala) -> Sala:
        """Registra uma instância de Sala validada no sistema."""
        if not isinstance(sala, Sala):
            raise ErroValidacao("O objeto informado deve ser uma instância de Sala.")
        if sala.sala_id in self._salas:
            raise ErroSalaJaCadastrada(f"Já existe uma sala cadastrada com o id '{sala.sala_id}'.")
        self._resolver_limites_duracao(sala)
        self._salas[sala.sala_id] = sala
        return sala

    def obter_sala(self, sala_id: str) -> Sala:
        """Retorna os dados de uma sala pelo identificador."""
        return self._obter_sala_validada(sala_id)

    def listar_salas(
        self,
        recurso: Optional[str] = None,
        capacidade_minima: Optional[int] = None,
    ) -> List[Sala]:
        """Lista as salas cadastradas, com filtros opcionais por recurso e capacidade."""
        recurso_filtro = _validar_texto_nao_vazio(recurso, "recurso") if recurso is not None else None
        cap_filtro = (
            _validar_inteiro_positivo(capacidade_minima, "capacidade_minima")
            if capacidade_minima is not None
            else None
        )
        salas = [
            sala
            for sala in self._salas.values()
            if (recurso_filtro is None or sala.possui_recurso(recurso_filtro))
            and (cap_filtro is None or sala.capacidade >= cap_filtro)
        ]
        return sorted(salas, key=lambda s: s.sala_id)

    # ------------------------------------------------------------------------
    # Gestão de Reservas
    # ------------------------------------------------------------------------

    def criar_reserva(
        self,
        sala_id: str,
        solicitante: str,
        data_reserva: date,
        hora_inicio: time,
        hora_fim: time,
        participantes: Optional[int] = None,
        reserva_id: Optional[str] = None,
    ) -> Reserva:
        """Cria uma nova reserva após validar regras de horário, duração, capacidade e conflitos."""
        sala = self._obter_sala_validada(sala_id)
        solicitante_validado = _validar_texto_nao_vazio(solicitante, "solicitante")
        data_validada = _validar_data(data_reserva, "data_reserva")
        faixa = FaixaHorario(hora_inicio, hora_fim)
        participantes_validados = (
            _validar_inteiro_positivo(participantes, "participantes")
            if participantes is not None
            else None
        )

        self._validar_horario_funcionamento(sala, faixa)
        self._validar_duracao(sala, faixa)
        self._validar_capacidade(sala, participantes_validados)
        self._verificar_conflitos(sala.sala_id, data_validada, faixa)

        id_final = self._resolver_id_reserva(reserva_id)
        agora = self._obter_agora()

        reserva = Reserva(
            reserva_id=id_final,
            sala_id=sala.sala_id,
            solicitante=solicitante_validado,
            data=data_validada,
            faixa_horario=faixa,
            participantes=participantes_validados,
            criada_em=agora,
        )
        self._reservas[reserva.reserva_id] = reserva
        self._reservas_por_sala_data.setdefault((sala.sala_id, data_validada), []).append(
            reserva.reserva_id
        )
        return reserva

    def cancelar_reserva(
        self,
        reserva_id: str,
        momento_cancelamento: Optional[datetime] = None,
    ) -> ComprovanteCancelamento:
        """Cancela uma reserva ativa aplicando a política de cancelamento e liberando o horário."""
        reserva = self._obter_reserva_validada(reserva_id)
        if not reserva.ativa:
            raise ErroCancelamentoNaoPermitido(
                f"A reserva '{reserva.reserva_id}' já foi cancelada anteriormente."
            )

        momento = (
            self._obter_agora()
            if momento_cancelamento is None
            else _validar_datetime_naive(momento_cancelamento, "momento_cancelamento")
        )
        nivel, percentual, antecedencia = self._politica_cancelamento.avaliar(
            inicio_reserva=reserva.inicio_datetime,
            momento_cancelamento=momento,
        )
        comprovante = ComprovanteCancelamento(
            reserva_id=reserva.reserva_id,
            cancelada_em=momento,
            antecedencia=antecedencia,
            nivel_penalidade=nivel,
            percentual_penalidade=percentual,
            horario_liberado=True,
        )
        reserva.marcar_cancelada(comprovante)
        return comprovante

    def obter_reserva(self, reserva_id: str) -> Reserva:
        """Recupera uma reserva pelo seu identificador."""
        return self._obter_reserva_validada(reserva_id)

    def listar_reservas(
        self,
        sala_id: Optional[str] = None,
        data_reserva: Optional[date] = None,
        apenas_ativas: bool = True,
    ) -> List[Reserva]:
        """Lista reservas em ordem cronológica com filtros opcionais."""
        sala_filtrada = self._obter_sala_validada(sala_id).sala_id if sala_id is not None else None
        data_filtrada = _validar_data(data_reserva, "data_reserva") if data_reserva is not None else None

        if sala_filtrada is not None and data_filtrada is not None:
            ids = self._reservas_por_sala_data.get((sala_filtrada, data_filtrada), [])
            candidatas = [self._reservas[rid] for rid in ids]
        else:
            candidatas = [
                r
                for r in self._reservas.values()
                if (sala_filtrada is None or r.sala_id == sala_filtrada)
                and (data_filtrada is None or r.data == data_filtrada)
            ]

        if apenas_ativas:
            candidatas = [r for r in candidatas if r.ativa]

        return sorted(
            candidatas,
            key=lambda r: (r.data, r.faixa_horario.inicio, r.faixa_horario.fim, r.reserva_id),
        )

    # ------------------------------------------------------------------------
    # Consulta de Disponibilidade
    # ------------------------------------------------------------------------

    def listar_horarios_disponiveis(
        self,
        sala_id: str,
        data_reserva: date,
        duracao_minima: Optional[timedelta] = None,
    ) -> List[FaixaHorario]:
        """Lista em ordem cronológica as faixas livres de uma sala em uma data."""
        sala = self._obter_sala_validada(sala_id)
        data_validada = _validar_data(data_reserva, "data_reserva")

        if duracao_minima is not None:
            min_dur = _validar_duracao_positiva(duracao_minima, "duracao_minima")
        else:
            min_dur, _ = self._resolver_limites_duracao(sala)

        reservas_ativas = self._obter_reservas_ativas_ordenadas(sala.sala_id, data_validada)

        horarios_livres: List[FaixaHorario] = []
        cursor = sala.hora_abertura

        for reserva in reservas_ativas:
            if reserva.hora_inicio > cursor:
                lacuna = FaixaHorario(cursor, reserva.hora_inicio)
                if lacuna.duracao >= min_dur:
                    horarios_livres.append(lacuna)
            if reserva.hora_fim > cursor:
                cursor = reserva.hora_fim

        if sala.hora_fechamento > cursor:
            lacuna_final = FaixaHorario(cursor, sala.hora_fechamento)
            if lacuna_final.duracao >= min_dur:
                horarios_livres.append(lacuna_final)

        return horarios_livres

    # ------------------------------------------------------------------------
    # Métodos Auxiliares Privados
    # ------------------------------------------------------------------------

    def _obter_sala_validada(self, sala_id: str) -> Sala:
        id_normalizado = _validar_texto_nao_vazio(sala_id, "sala_id")
        sala = self._salas.get(id_normalizado)
        if sala is None:
            raise ErroSalaNaoEncontrada(f"Sala '{id_normalizado}' não encontrada.")
        return sala

    def _obter_reserva_validada(self, reserva_id: str) -> Reserva:
        id_normalizado = _validar_texto_nao_vazio(reserva_id, "reserva_id")
        reserva = self._reservas.get(id_normalizado)
        if reserva is None:
            raise ErroReservaNaoEncontrada(f"Reserva '{id_normalizado}' não encontrada.")
        return reserva

    def _obter_agora(self) -> datetime:
        return _validar_datetime_naive(self._relogio(), "relogio")

    def _resolver_id_reserva(self, reserva_id: Optional[str]) -> str:
        if reserva_id is not None:
            id_validado = _validar_texto_nao_vazio(reserva_id, "reserva_id")
            if id_validado in self._reservas:
                raise ErroValidacao(f"Já existe uma reserva com o identificador '{id_validado}'.")
            return id_validado

        while True:
            novo_id = uuid.uuid4().hex[:12]
            if novo_id not in self._reservas:
                return novo_id

    def _resolver_limites_duracao(self, sala: Sala) -> Tuple[timedelta, Optional[timedelta]]:
        min_dur = sala.duracao_minima if sala.duracao_minima is not None else self._duracao_minima_padrao
        max_dur = sala.duracao_maxima if sala.duracao_maxima is not None else self._duracao_maxima_padrao
        if max_dur is not None and min_dur > max_dur:
            raise ErroValidacao(
                f"Limites de duração incompatíveis para a sala '{sala.sala_id}': "
                f"mínimo ({min_dur}) maior que máximo ({max_dur})."
            )
        return min_dur, max_dur

    @staticmethod
    def _validar_horario_funcionamento(sala: Sala, faixa: FaixaHorario) -> None:
        if not sala.esta_no_funcionamento(faixa):
            raise ErroForaHorarioFuncionamento(
                f"A faixa {faixa} está fora do horário de funcionamento da sala "
                f"'{sala.sala_id}' ({sala.horario_funcionamento})."
            )

    def _validar_duracao(self, sala: Sala, faixa: FaixaHorario) -> None:
        min_dur, max_dur = self._resolver_limites_duracao(sala)
        duracao = faixa.duracao
        if duracao < min_dur:
            raise ErroDuracaoInvalida(
                f"Duração ({duracao}) inferior ao mínimo permitido ({min_dur})."
            )
        if max_dur is not None and duracao > max_dur:
            raise ErroDuracaoInvalida(
                f"Duração ({duracao}) superior ao máximo permitido ({max_dur})."
            )

    @staticmethod
    def _validar_capacidade(sala: Sala, participantes: Optional[int]) -> None:
        if participantes is not None and not sala.suporta_participantes(participantes):
            raise ErroCapacidadeExcedida(
                f"Número de participantes ({participantes}) excede a capacidade da sala "
                f"'{sala.sala_id}' ({sala.capacidade})."
            )

    def _obter_reservas_ativas_ordenadas(self, sala_id: str, data_reserva: date) -> List[Reserva]:
        ids = self._reservas_por_sala_data.get((sala_id, data_reserva), [])
        ativas = [self._reservas[rid] for rid in ids if self._reservas[rid].ativa]
        ativas.sort(key=lambda r: (r.faixa_horario.inicio, r.faixa_horario.fim))
        return ativas

    def _verificar_conflitos(self, sala_id: str, data_reserva: date, faixa: FaixaHorario) -> None:
        for existente in self._obter_reservas_ativas_ordenadas(sala_id, data_reserva):
            if existente.faixa_horario.sobrepoe(faixa):
                raise ErroConflitoHorario(
                    f"Conflito na sala '{sala_id}' em {data_reserva.isoformat()}: "
                    f"faixa {faixa} sobrepõe a reserva ativa '{existente.reserva_id}' "
                    f"({existente.faixa_horario})."
                )


# ============================================================================
# Demonstração Executável
# ============================================================================


def _executar_demonstracao() -> None:
    sistema = SistemaAgendamento(
        duracao_minima_padrao=timedelta(minutes=30),
        duracao_maxima_padrao=timedelta(hours=4),
    )

    sala = sistema.cadastrar_sala(
        sala_id="CONS-01",
        nome="Consultório Cardiologia",
        capacidade=3,
        hora_abertura=time(8, 0),
        hora_fechamento=time(18, 0),
        recursos=["Maca", "Monitor", "Computador"],
    )
    assert sala.possui_recurso("Monitor")

    data_alvo = date(2026, 12, 10)

    # 1. Reservas válidas e adjacentes
    r1 = sistema.criar_reserva("CONS-01", "Dr. Silva", data_alvo, time(8, 0), time(9, 30), participantes=2)
    r2 = sistema.criar_reserva("CONS-01", "Dra. Costa", data_alvo, time(9, 30), time(11, 0))
    r3 = sistema.criar_reserva("CONS-01", "Dr. Lima", data_alvo, time(14, 0), time(16, 0), participantes=3)

    # 2. Validações e conflitos
    for fn in (
        lambda: sistema.criar_reserva("CONS-01", "X", data_alvo, time(9, 0), time(10, 0)),
        lambda: sistema.criar_reserva("CONS-01", "X", data_alvo, time(11, 0), time(12, 0), participantes=5),
        lambda: sistema.criar_reserva("CONS-01", "X", data_alvo, time(7, 30), time(8, 30)),
        lambda: sistema.criar_reserva("CONS-01", "X", data_alvo, time(11, 0), time(11, 15)),
        lambda: sistema.criar_reserva("CONS-01", "X", data_alvo, time(12, 0), time(11, 0)),
    ):
        try:
            fn()
            raise AssertionError("Era esperada uma exceção de validação/conflito.")
        except ErroAgendamento:
            pass

    # 3. Disponibilidade em ordem cronológica
    livres_1h = sistema.listar_horarios_disponiveis("CONS-01", data_alvo, duracao_minima=timedelta(hours=1))
    assert livres_1h == [
        FaixaHorario(time(11, 0), time(14, 0)),
        FaixaHorario(time(16, 0), time(18, 0)),
    ]

    livres_2h30 = sistema.listar_horarios_disponiveis(
        "CONS-01", data_alvo, duracao_minima=timedelta(hours=2, minutes=30)
    )
    assert livres_2h30 == [FaixaHorario(time(11, 0), time(14, 0))]

    # 4. Política de cancelamento e liberação de horário
    comp_sem_pen = sistema.cancelar_reserva(r3.reserva_id, datetime(2026, 12, 9, 10, 0))
    assert comp_sem_pen.nivel_penalidade == NivelPenalidade.SEM_PENALIDADE
    assert comp_sem_pen.percentual_penalidade == 0.0

    assert sistema.listar_horarios_disponiveis("CONS-01", data_alvo, timedelta(hours=1)) == [
        FaixaHorario(time(11, 0), time(18, 0))
    ]

    r4 = sistema.criar_reserva("CONS-01", "Dra. Ana", data_alvo, time(14, 30), time(15, 30))
    comp_parcial = sistema.cancelar_reserva(r4.reserva_id, datetime(2026, 12, 10, 10, 0))
    assert comp_parcial.nivel_penalidade == NivelPenalidade.PENALIDADE_PARCIAL
    assert comp_parcial.percentual_penalidade == 0.5

    comp_integral = sistema.cancelar_reserva(r2.reserva_id, datetime(2026, 12, 10, 8, 30))
    assert comp_integral.nivel_penalidade == NivelPenalidade.PENALIDADE_INTEGRAL
    assert comp_integral.percentual_penalidade == 1.0

    # Bloqueio de duplo cancelamento e de reserva já iniciada
    for tentativa in (
        lambda: sistema.cancelar_reserva(r2.reserva_id, datetime(2026, 12, 10, 8, 40)),
        lambda: sistema.cancelar_reserva(r1.reserva_id, datetime(2026, 12, 10, 8, 15)),
    ):
        try:
            tentativa()
            raise AssertionError("Era esperado ErroCancelamentoNaoPermitido.")
        except ErroCancelamentoNaoPermitido:
            pass

    # Política com bloqueio para menos de 2h de antecedência
    sistema_estrito = SistemaAgendamento(
        politica_cancelamento=PoliticaCancelamento(bloquear_abaixo_antecedencia_minima=True)
    )
    sistema_estrito.cadastrar_sala("SALA-02", "Reunião", 8, time(8, 0), time(18, 0))
    r_estrita = sistema_estrito.criar_reserva("SALA-02", "Equipe", data_alvo, time(12, 0), time(13, 0))
    try:
        sistema_estrito.cancelar_reserva(r_estrita.reserva_id, datetime(2026, 12, 10, 11, 0))
        raise AssertionError("Era esperado bloqueio pela política estrita.")
    except ErroCancelamentoNaoPermitido:
        pass

    print("Todas as verificações do Sistema de Agendamento foram concluídas com sucesso.")


if __name__ == "__main__":
    _executar_demonstracao()
