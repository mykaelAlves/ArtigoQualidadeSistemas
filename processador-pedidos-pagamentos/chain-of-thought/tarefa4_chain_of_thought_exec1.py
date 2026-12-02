from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import re
import secrets
from typing import Any, Callable
import uuid


_CENTAVOS = Decimal("0.01")
_REGEX_EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
_REGEX_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_REGEX_VALIDADE_CARTAO = re.compile(r"^(0[1-9]|1[0-2])/(\d{2}|\d{4})$")
_REGEX_RASTREAMENTO = re.compile(r"^[A-Za-z0-9_-]{4,50}$")


# ---------------------------------------------------------------------------
# Exceções do Domínio
# ---------------------------------------------------------------------------


class ProcessadorPedidosError(Exception):
    """Exceção base para erros do processador de pedidos e pagamentos."""


class PedidoInvalidoError(ProcessadorPedidosError):
    """Erro de validação nos dados de cliente, itens ou criação do pedido."""


class PedidoNaoEncontradoError(ProcessadorPedidosError):
    """Erro lançado quando o identificador do pedido não existe no processador."""


class TransicaoEstadoInvalidaError(ProcessadorPedidosError):
    """Erro lançado quando uma transição viola a máquina de estados do pedido."""

    def __init__(
        self,
        estado_atual: EstadoPedido,
        estado_destino: EstadoPedido,
        mensagem: str | None = None,
    ) -> None:
        self.estado_atual = estado_atual
        self.estado_destino = estado_destino
        detalhe = mensagem or (
            f"Transição inválida de '{estado_atual.value}' para '{estado_destino.value}'."
        )
        super().__init__(detalhe)


class DadosPagamentoInvalidosError(ProcessadorPedidosError):
    """Erro lançado quando dados do meio de pagamento são inválidos."""


class RegraPagamentoError(ProcessadorPedidosError):
    """Erro lançado quando uma regra financeira ou de liquidação é violada."""


class BoletoVencidoError(RegraPagamentoError):
    """Erro lançado ao tentar liquidar um boleto após a data de vencimento."""


class RastreamentoInvalidoError(ProcessadorPedidosError):
    """Erro lançado quando o código de rastreamento é ausente ou inválido."""


# ---------------------------------------------------------------------------
# Enumerações
# ---------------------------------------------------------------------------


class EstadoPedido(str, Enum):
    CRIADO = "CRIADO"
    PAGO = "PAGO"
    ENVIADO = "ENVIADO"
    CANCELADO = "CANCELADO"


class StatusPagamento(str, Enum):
    PENDENTE = "PENDENTE"
    APROVADO = "APROVADO"
    ESTORNADO = "ESTORNADO"
    EXPIRADO = "EXPIRADO"
    CANCELADO = "CANCELADO"


class TipoMetodoPagamento(str, Enum):
    CARTAO_CREDITO = "CARTAO_CREDITO"
    PIX = "PIX"
    BOLETO = "BOLETO"


class TipoChavePix(str, Enum):
    CPF = "CPF"
    EMAIL = "EMAIL"
    TELEFONE = "TELEFONE"
    ALEATORIA = "ALEATORIA"


# ---------------------------------------------------------------------------
# Funções Auxiliares Monetárias e de Validação
# ---------------------------------------------------------------------------


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


def _para_decimal(
    valor: Decimal | int | float | str,
    nome_campo: str,
    excecao: type[ProcessadorPedidosError] = PedidoInvalidoError,
) -> Decimal:
    if isinstance(valor, bool):
        raise excecao(f"Campo '{nome_campo}' não aceita valores booleanos.")
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise excecao(f"Valor numérico inválido para '{nome_campo}': {valor!r}.") from exc
    if not dec.is_finite():
        raise excecao(f"Campo '{nome_campo}' deve ser um número finito.")
    return dec


def _validar_luhn(numero_digitos: str) -> bool:
    if not numero_digitos.isdigit() or not numero_digitos.isascii():
        return False
    if not (13 <= len(numero_digitos) <= 19) or set(numero_digitos) == {"0"}:
        return False

    soma = 0
    for indice, caractere in enumerate(reversed(numero_digitos)):
        digito = int(caractere)
        if indice % 2 == 1:
            digito *= 2
            if digito > 9:
                digito -= 9
        soma += digito
    return soma % 10 == 0


def _validar_cpf(cpf_bruto: str) -> str | None:
    digitos = re.sub(r"\D", "", cpf_bruto)
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return None

    for tamanho in (9, 10):
        peso_inicial = tamanho + 1
        soma = sum(int(digitos[i]) * (peso_inicial - i) for i in range(tamanho))
        verificador = (soma * 10) % 11
        if verificador == 10:
            verificador = 0
        if verificador != int(digitos[tamanho]):
            return None

    return digitos


def _modulo_10(bloco: str) -> int:
    soma = 0
    for indice, caractere in enumerate(reversed(bloco)):
        produto = int(caractere) * (2 if indice % 2 == 0 else 1)
        if produto > 9:
            produto -= 9
        soma += produto
    return (10 - (soma % 10)) % 10


def _modulo_11_boleto(bloco: str) -> int:
    soma = 0
    peso = 2
    for caractere in reversed(bloco):
        soma += int(caractere) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - (soma % 11)
    return 1 if dv in (0, 10, 11) else dv


# ---------------------------------------------------------------------------
# Entidades de Domínio do Pedido
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Cliente:
    nome: str
    email: str
    documento: str | None = None
    id_cliente: str = field(
        default_factory=lambda: f"CLI-{uuid.uuid4().hex[:8].upper()}"
    )

    def __post_init__(self) -> None:
        if not isinstance(self.nome, str) or not self.nome.strip():
            raise PedidoInvalidoError("Nome do cliente é obrigatório.")
        if not isinstance(self.email, str) or not _REGEX_EMAIL.match(self.email.strip()):
            raise PedidoInvalidoError("E-mail do cliente é inválido.")
        if not isinstance(self.id_cliente, str) or not self.id_cliente.strip():
            raise PedidoInvalidoError("Identificador do cliente é inválido.")

        doc_limpo: str | None = None
        if self.documento is not None:
            if not isinstance(self.documento, str) or not self.documento.strip():
                raise PedidoInvalidoError("Documento do cliente não pode ser vazio.")
            doc_limpo = self.documento.strip()

        object.__setattr__(self, "nome", self.nome.strip())
        object.__setattr__(self, "email", self.email.strip().lower())
        object.__setattr__(self, "documento", doc_limpo)
        object.__setattr__(self, "id_cliente", self.id_cliente.strip())

    def para_dict(self) -> dict[str, Any]:
        return {
            "id_cliente": self.id_cliente,
            "nome": self.nome,
            "email": self.email,
            "documento": self.documento,
        }


@dataclass(frozen=True)
class ItemPedido:
    produto: str
    quantidade: int
    preco_unitario: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.produto, str) or not self.produto.strip():
            raise PedidoInvalidoError("Nome do produto é obrigatório.")
        if (
            not isinstance(self.quantidade, int)
            or isinstance(self.quantidade, bool)
            or self.quantidade <= 0
        ):
            raise PedidoInvalidoError("Quantidade do item deve ser um inteiro positivo.")

        preco_bruto = _para_decimal(
            self.preco_unitario, "preco_unitario", PedidoInvalidoError
        )
        if preco_bruto <= Decimal("0"):
            raise PedidoInvalidoError("Preço unitário deve ser maior que zero.")
        preco_arredondado = _arredondar_moeda(preco_bruto)
        if preco_arredondado <= Decimal("0.00"):
            raise PedidoInvalidoError("Preço unitário deve ser maior que R$ 0,00.")

        object.__setattr__(self, "produto", self.produto.strip())
        object.__setattr__(self, "preco_unitario", preco_arredondado)

    @property
    def subtotal(self) -> Decimal:
        return _arredondar_moeda(self.preco_unitario * self.quantidade)

    def para_dict(self) -> dict[str, Any]:
        return {
            "produto": self.produto,
            "quantidade": self.quantidade,
            "preco_unitario": f"{self.preco_unitario:.2f}",
            "subtotal": f"{self.subtotal:.2f}",
        }


@dataclass(frozen=True)
class TransicaoEstado:
    estado_anterior: EstadoPedido | None
    novo_estado: EstadoPedido
    data_hora: datetime
    observacao: str

    def para_dict(self) -> dict[str, Any]:
        return {
            "estado_anterior": (
                self.estado_anterior.value if self.estado_anterior else None
            ),
            "novo_estado": self.novo_estado.value,
            "data_hora": self.data_hora.isoformat(),
            "observacao": self.observacao,
        }


class Pagamento:
    """Representa o ciclo de vida financeiro associado a um pedido."""

    def __init__(
        self,
        pedido_id: str,
        metodo: TipoMetodoPagamento,
        status: StatusPagamento,
        valor_original: Decimal,
        desconto: Decimal,
        juros: Decimal,
        valor_final: Decimal,
        criado_em: datetime,
        codigo_transacao: str | None = None,
        confirmado_em: datetime | None = None,
        detalhes: dict[str, Any] | None = None,
        id_pagamento: str | None = None,
    ) -> None:
        self._id_pagamento = id_pagamento or f"PAG-{uuid.uuid4().hex[:10].upper()}"
        self._pedido_id = pedido_id
        self._metodo = metodo
        self._status = status
        self._valor_original = _arredondar_moeda(valor_original)
        self._desconto = _arredondar_moeda(desconto)
        self._juros = _arredondar_moeda(juros)
        self._valor_final = _arredondar_moeda(valor_final)
        self._criado_em = criado_em
        self._codigo_transacao = codigo_transacao
        self._confirmado_em = confirmado_em
        self._estornado_em: datetime | None = None
        self._codigo_estorno: str | None = None
        self._detalhes: dict[str, Any] = dict(detalhes or {})

    @property
    def id_pagamento(self) -> str:
        return self._id_pagamento

    @property
    def pedido_id(self) -> str:
        return self._pedido_id

    @property
    def metodo(self) -> TipoMetodoPagamento:
        return self._metodo

    @property
    def status(self) -> StatusPagamento:
        return self._status

    @property
    def valor_original(self) -> Decimal:
        return self._valor_original

    @property
    def desconto(self) -> Decimal:
        return self._desconto

    @property
    def juros(self) -> Decimal:
        return self._juros

    @property
    def valor_final(self) -> Decimal:
        return self._valor_final

    @property
    def criado_em(self) -> datetime:
        return self._criado_em

    @property
    def codigo_transacao(self) -> str | None:
        return self._codigo_transacao

    @property
    def confirmado_em(self) -> datetime | None:
        return self._confirmado_em

    @property
    def estornado_em(self) -> datetime | None:
        return self._estornado_em

    @property
    def codigo_estorno(self) -> str | None:
        return self._codigo_estorno

    @property
    def detalhes(self) -> dict[str, Any]:
        return dict(self._detalhes)

    def aprovar(
        self,
        codigo_transacao: str,
        confirmado_em: datetime,
        detalhes_extras: dict[str, Any] | None = None,
    ) -> None:
        if self._status != StatusPagamento.PENDENTE:
            raise RegraPagamentoError(
                f"Não é possível aprovar pagamento com status '{self._status.value}'."
            )
        self._status = StatusPagamento.APROVADO
        self._codigo_transacao = codigo_transacao
        self._confirmado_em = confirmado_em
        if detalhes_extras:
            self._detalhes.update(detalhes_extras)

    def marcar_expirado(self, data_hora: datetime) -> None:
        if self._status != StatusPagamento.PENDENTE:
            raise RegraPagamentoError(
                f"Não é possível expirar pagamento com status '{self._status.value}'."
            )
        self._status = StatusPagamento.EXPIRADO
        self._detalhes["expirado_em"] = data_hora.isoformat()

    def cancelar(self, data_hora: datetime, motivo: str) -> None:
        if self._status != StatusPagamento.PENDENTE:
            raise RegraPagamentoError(
                f"Somente pagamentos pendentes podem ser cancelados (atual: '{self._status.value}')."
            )
        self._status = StatusPagamento.CANCELADO
        self._detalhes["cancelado_em"] = data_hora.isoformat()
        self._detalhes["motivo_cancelamento"] = motivo

    def estornar(
        self,
        codigo_estorno: str,
        estornado_em: datetime,
        motivo: str,
    ) -> None:
        if self._status != StatusPagamento.APROVADO:
            raise RegraPagamentoError(
                f"Somente pagamentos aprovados podem ser estornados (atual: '{self._status.value}')."
            )
        self._status = StatusPagamento.ESTORNADO
        self._codigo_estorno = codigo_estorno
        self._estornado_em = estornado_em
        self._detalhes["motivo_estorno"] = motivo
        self._detalhes["valor_estornado"] = f"{self._valor_final:.2f}"

    def para_dict(self) -> dict[str, Any]:
        return {
            "id_pagamento": self._id_pagamento,
            "metodo": self._metodo.value,
            "status": self._status.value,
            "valor_original": f"{self._valor_original:.2f}",
            "desconto": f"{self._desconto:.2f}",
            "juros": f"{self._juros:.2f}",
            "valor_final": f"{self._valor_final:.2f}",
            "codigo_transacao": self._codigo_transacao,
            "criado_em": self._criado_em.isoformat(),
            "confirmado_em": (
                self._confirmado_em.isoformat() if self._confirmado_em else None
            ),
            "codigo_estorno": self._codigo_estorno,
            "estornado_em": (
                self._estornado_em.isoformat() if self._estornado_em else None
            ),
            "detalhes": dict(self._detalhes),
        }


class Pedido:
    """Pedido com encapsulamento de estado e máquina de transições estrita."""

    _TRANSICOES_VALIDAS: dict[EstadoPedido, frozenset[EstadoPedido]] = {
        EstadoPedido.CRIADO: frozenset({EstadoPedido.PAGO, EstadoPedido.CANCELADO}),
        EstadoPedido.PAGO: frozenset({EstadoPedido.ENVIADO, EstadoPedido.CANCELADO}),
        EstadoPedido.ENVIADO: frozenset(),
        EstadoPedido.CANCELADO: frozenset(),
    }

    def __init__(
        self,
        cliente: Cliente,
        itens: list[ItemPedido] | tuple[ItemPedido, ...],
        pedido_id: str | None = None,
        criado_em: datetime | None = None,
    ) -> None:
        if not isinstance(cliente, Cliente):
            raise PedidoInvalidoError("Cliente informado é inválido.")
        if not isinstance(itens, (list, tuple)) or not itens:
            raise PedidoInvalidoError("O pedido deve conter ao menos um item.")
        if not all(isinstance(item, ItemPedido) for item in itens):
            raise PedidoInvalidoError("Todos os itens devem ser instâncias de ItemPedido.")

        if pedido_id is not None:
            if not isinstance(pedido_id, str) or not pedido_id.strip():
                raise PedidoInvalidoError("Identificador do pedido inválido.")
            id_resolvido = pedido_id.strip()
        else:
            id_resolvido = f"PED-{uuid.uuid4().hex[:10].upper()}"

        self._id = id_resolvido
        self._cliente = cliente
        self._itens: tuple[ItemPedido, ...] = tuple(itens)
        self._criado_em = criado_em or datetime.now(timezone.utc)
        self._estado = EstadoPedido.CRIADO
        self._historico: list[TransicaoEstado] = [
            TransicaoEstado(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                data_hora=self._criado_em,
                observacao="Pedido criado.",
            )
        ]
        self._pagamento: Pagamento | None = None
        self._codigo_rastreamento: str | None = None
        self._transportadora: str | None = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def cliente(self) -> Cliente:
        return self._cliente

    @property
    def itens(self) -> tuple[ItemPedido, ...]:
        return self._itens

    @property
    def valor_total(self) -> Decimal:
        total = sum((item.subtotal for item in self._itens), Decimal("0.00"))
        return _arredondar_moeda(total)

    @property
    def estado(self) -> EstadoPedido:
        return self._estado

    @property
    def criado_em(self) -> datetime:
        return self._criado_em

    @property
    def historico(self) -> tuple[TransicaoEstado, ...]:
        return tuple(self._historico)

    @property
    def pagamento(self) -> Pagamento | None:
        return self._pagamento

    @property
    def codigo_rastreamento(self) -> str | None:
        return self._codigo_rastreamento

    @property
    def transportadora(self) -> str | None:
        return self._transportadora

    def pode_transicionar_para(self, novo_estado: EstadoPedido) -> bool:
        return novo_estado in self._TRANSICOES_VALIDAS[self._estado]

    def transicionar_para(
        self,
        novo_estado: EstadoPedido,
        observacao: str = "",
        data_hora: datetime | None = None,
    ) -> TransicaoEstado:
        if not isinstance(novo_estado, EstadoPedido):
            raise PedidoInvalidoError("Estado de destino inválido.")
        if not self.pode_transicionar_para(novo_estado):
            raise TransicaoEstadoInvalidaError(self._estado, novo_estado)

        instante = data_hora or datetime.now(timezone.utc)
        texto_obs = (observacao or "").strip() or (
            f"Estado alterado de {self._estado.value} para {novo_estado.value}."
        )
        transicao = TransicaoEstado(
            estado_anterior=self._estado,
            novo_estado=novo_estado,
            data_hora=instante,
            observacao=texto_obs,
        )
        self._estado = novo_estado
        self._historico.append(transicao)
        return transicao

    def registrar_pagamento(self, pagamento: Pagamento) -> None:
        if not isinstance(pagamento, Pagamento):
            raise DadosPagamentoInvalidosError("Objeto de pagamento inválido.")
        self._pagamento = pagamento

    def registrar_despacho(
        self,
        codigo_rastreamento: str,
        transportadora: str | None,
        data_hora: datetime,
    ) -> TransicaoEstado:
        if (
            not isinstance(codigo_rastreamento, str)
            or not _REGEX_RASTREAMENTO.match(codigo_rastreamento.strip())
        ):
            raise RastreamentoInvalidoError(
                "Código de rastreamento inválido. Informe de 4 a 50 caracteres alfanuméricos."
            )

        codigo_limpo = codigo_rastreamento.strip().upper()
        transp_limpa = (
            transportadora.strip()
            if isinstance(transportadora, str) and transportadora.strip()
            else None
        )

        detalhe_transp = f" via {transp_limpa}" if transp_limpa else ""
        transicao = self.transicionar_para(
            EstadoPedido.ENVIADO,
            observacao=f"Pedido despachado{detalhe_transp}. Rastreio: {codigo_limpo}.",
            data_hora=data_hora,
        )
        self._codigo_rastreamento = codigo_limpo
        self._transportadora = transp_limpa
        return transicao


# ---------------------------------------------------------------------------
# Métodos de Pagamento (Strategy Pattern)
# ---------------------------------------------------------------------------


class MetodoPagamento(ABC):
    """Contrato abstrato para estratégias de pagamento."""

    @property
    @abstractmethod
    def tipo(self) -> TipoMetodoPagamento:
        """Retorna o identificador do tipo de método de pagamento."""

    @abstractmethod
    def validar(self, data_referencia: date) -> None:
        """Valida os dados do método de pagamento em relação à data informada."""

    @abstractmethod
    def calcular_valores(self, valor_base: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        """Retorna a tupla (desconto, juros, valor_final) para o valor base."""

    @abstractmethod
    def processar(self, pedido: Pedido, agora: datetime) -> Pagamento:
        """Executa o pagamento e retorna a entidade Pagamento resultante."""


@dataclass
class PagamentoCartaoCredito(MetodoPagamento):
    numero_cartao: str = field(repr=False)
    validade: str
    cvv: str = field(repr=False)
    titular: str
    parcelas: int = 1
    max_parcelas: int = 12
    parcelas_sem_juros: int = 3
    taxa_juros_mensal: Decimal = Decimal("0.02")
    valor_minimo_parcela: Decimal = Decimal("20.00")

    def __post_init__(self) -> None:
        self._validar_politicas()
        self._validar_e_mascarar_dados()

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.CARTAO_CREDITO

    def _validar_politicas(self) -> None:
        if (
            not isinstance(self.max_parcelas, int)
            or isinstance(self.max_parcelas, bool)
            or self.max_parcelas < 1
        ):
            raise DadosPagamentoInvalidosError("Máximo de parcelas deve ser >= 1.")
        if (
            not isinstance(self.parcelas_sem_juros, int)
            or isinstance(self.parcelas_sem_juros, bool)
            or not (0 <= self.parcelas_sem_juros <= self.max_parcelas)
        ):
            raise DadosPagamentoInvalidosError(
                "Limite de parcelas sem juros deve estar entre 0 e o máximo de parcelas."
            )
        if (
            not isinstance(self.parcelas, int)
            or isinstance(self.parcelas, bool)
            or not (1 <= self.parcelas <= self.max_parcelas)
        ):
            raise DadosPagamentoInvalidosError(
                f"Número de parcelas permitido: entre 1 e {self.max_parcelas}."
            )

        self.taxa_juros_mensal = _para_decimal(
            self.taxa_juros_mensal, "taxa_juros_mensal", DadosPagamentoInvalidosError
        )
        if self.taxa_juros_mensal < Decimal("0"):
            raise DadosPagamentoInvalidosError("Taxa de juros não pode ser negativa.")

        self.valor_minimo_parcela = _arredondar_moeda(
            _para_decimal(
                self.valor_minimo_parcela,
                "valor_minimo_parcela",
                DadosPagamentoInvalidosError,
            )
        )
        if self.valor_minimo_parcela < Decimal("0.00"):
            raise DadosPagamentoInvalidosError(
                "Valor mínimo da parcela não pode ser negativo."
            )

    def _validar_e_mascarar_dados(self) -> None:
        if not isinstance(self.titular, str) or not self.titular.strip():
            raise DadosPagamentoInvalidosError("Nome do titular do cartão é obrigatório.")
        self.titular = self.titular.strip().upper()

        if not isinstance(self.numero_cartao, str):
            raise DadosPagamentoInvalidosError("Número do cartão inválido.")
        digitos = re.sub(r"[\s-]+", "", self.numero_cartao)
        if not _validar_luhn(digitos):
            raise DadosPagamentoInvalidosError(
                "Número do cartão inválido (falha na verificação de dígitos/Luhn)."
            )

        if not isinstance(self.cvv, str) or not re.match(r"^\d{3,4}$", self.cvv.strip()):
            raise DadosPagamentoInvalidosError("CVV inválido; informe 3 ou 4 dígitos.")

        if not isinstance(self.validade, str):
            raise DadosPagamentoInvalidosError("Data de validade do cartão inválida.")
        match_val = _REGEX_VALIDADE_CARTAO.match(self.validade.strip())
        if not match_val:
            raise DadosPagamentoInvalidosError(
                "Data de validade deve seguir o formato MM/AA ou MM/AAAA."
            )

        mes = int(match_val.group(1))
        ano_raw = match_val.group(2)
        ano = int(ano_raw) + 2000 if len(ano_raw) == 2 else int(ano_raw)

        self._mes_validade = mes
        self._ano_validade = ano
        self._ultimos_digitos = digitos[-4:]
        self._numero_mascarado = f"**** **** **** {self._ultimos_digitos}"
        self.validade = f"{mes:02d}/{ano}"
        # Descarta dados sensíveis brutos após validação inicial
        self.numero_cartao = self._numero_mascarado
        self.cvv = "***"

    def validar(self, data_referencia: date) -> None:
        if (self._ano_validade, self._mes_validade) < (
            data_referencia.year,
            data_referencia.month,
        ):
            raise DadosPagamentoInvalidosError(
                f"Cartão de crédito vencido ({self.validade})."
            )

    def calcular_valores(self, valor_base: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        valor_base = _arredondar_moeda(valor_base)
        if self.parcelas <= self.parcelas_sem_juros:
            return Decimal("0.00"), Decimal("0.00"), valor_base

        fator = (Decimal("1") + self.taxa_juros_mensal) ** self.parcelas
        valor_final = _arredondar_moeda(valor_base * fator)
        juros = valor_final - valor_base
        return Decimal("0.00"), juros, valor_final

    def processar(self, pedido: Pedido, agora: datetime) -> Pagamento:
        self.validar(agora.date())
        desconto, juros, valor_final = self.calcular_valores(pedido.valor_total)
        valor_parcela = _arredondar_moeda(valor_final / self.parcelas)

        if self.parcelas > 1 and valor_parcela < self.valor_minimo_parcela:
            raise RegraPagamentoError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo "
                f"permitido de R$ {self.valor_minimo_parcela:.2f}."
            )

        codigo_transacao = f"CC-{uuid.uuid4().hex[:12].upper()}"
        detalhes = {
            "cartao_mascarado": self._numero_mascarado,
            "ultimos_digitos": self._ultimos_digitos,
            "titular": self.titular,
            "validade": self.validade,
            "parcelas": self.parcelas,
            "valor_parcela": f"{valor_parcela:.2f}",
            "com_juros": self.parcelas > self.parcelas_sem_juros,
            "taxa_juros_mensal": (
                f"{self.taxa_juros_mensal:.4f}"
                if self.parcelas > self.parcelas_sem_juros
                else "0.0000"
            ),
        }
        return Pagamento(
            pedido_id=pedido.id,
            metodo=self.tipo,
            status=StatusPagamento.APROVADO,
            valor_original=pedido.valor_total,
            desconto=desconto,
            juros=juros,
            valor_final=valor_final,
            criado_em=agora,
            codigo_transacao=codigo_transacao,
            confirmado_em=agora,
            detalhes=detalhes,
        )


@dataclass
class PagamentoPix(MetodoPagamento):
    chave_pix: str
    tipo_chave: TipoChavePix | None = None
    desconto_percentual: Decimal = Decimal("0.05")

    def __post_init__(self) -> None:
        self.desconto_percentual = _para_decimal(
            self.desconto_percentual,
            "desconto_percentual",
            DadosPagamentoInvalidosError,
        )
        if not (Decimal("0") <= self.desconto_percentual < Decimal("1")):
            raise DadosPagamentoInvalidosError(
                "Desconto Pix deve estar entre 0 (inclusive) e 1 (exclusivo)."
            )
        if self.tipo_chave is not None and not isinstance(self.tipo_chave, TipoChavePix):
            raise DadosPagamentoInvalidosError("Tipo de chave Pix inválido.")

        self._tipo_resolvido, self._chave_normalizada = self._validar_chave_pix()

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.PIX

    def _validar_chave_pix(self) -> tuple[TipoChavePix, str]:
        if not isinstance(self.chave_pix, str) or not self.chave_pix.strip():
            raise DadosPagamentoInvalidosError("Chave Pix não pode ser vazia.")
        chave = self.chave_pix.strip()

        if self.tipo_chave == TipoChavePix.CPF:
            return TipoChavePix.CPF, self._extrair_cpf(chave)
        if self.tipo_chave == TipoChavePix.EMAIL:
            return TipoChavePix.EMAIL, self._extrair_email(chave)
        if self.tipo_chave == TipoChavePix.TELEFONE:
            return TipoChavePix.TELEFONE, self._extrair_telefone(chave)
        if self.tipo_chave == TipoChavePix.ALEATORIA:
            return TipoChavePix.ALEATORIA, self._extrair_aleatoria(chave)

        # Detecção automática não ambígua quando tipo_chave não é especificado
        if "@" in chave:
            return TipoChavePix.EMAIL, self._extrair_email(chave)
        if _REGEX_UUID.match(chave):
            return TipoChavePix.ALEATORIA, chave.lower()
        if chave.startswith("+") or re.match(r"^\(\d{2}\)\s*9?\d{4}-?\d{4}$", chave):
            return TipoChavePix.TELEFONE, self._extrair_telefone(chave)
        if re.match(r"^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$", chave):
            return TipoChavePix.CPF, self._extrair_cpf(chave)

        raise DadosPagamentoInvalidosError(
            "Formato de chave Pix inválido. Use CPF, e-mail, telefone (+55...) ou chave aleatória UUID."
        )

    @staticmethod
    def _extrair_cpf(chave: str) -> str:
        if not re.match(r"^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$", chave):
            raise DadosPagamentoInvalidosError("Formato de chave Pix CPF inválido.")
        cpf = _validar_cpf(chave)
        if cpf is None:
            raise DadosPagamentoInvalidosError("Chave Pix CPF possui dígitos verificadores inválidos.")
        return cpf

    @staticmethod
    def _extrair_email(chave: str) -> str:
        if len(chave) > 77 or not _REGEX_EMAIL.match(chave):
            raise DadosPagamentoInvalidosError("Chave Pix e-mail inválida.")
        return chave.lower()

    @staticmethod
    def _extrair_telefone(chave: str) -> str:
        limpo = re.sub(r"[\s().-]+", "", chave)
        if limpo.startswith("+"):
            if not re.match(r"^\+[1-9]\d{9,14}$", limpo):
                raise DadosPagamentoInvalidosError("Telefone Pix em formato E.164 inválido.")
            if limpo.startswith("+55") and not re.match(
                r"^\+55[1-9]{2}(?:9\d{8}|[2-9]\d{7})$", limpo
            ):
                raise DadosPagamentoInvalidosError("Telefone brasileiro Pix inválido.")
            return limpo

        if re.match(r"^[1-9]{2}(?:9\d{8}|[2-9]\d{7})$", limpo):
            return f"+55{limpo}"
        raise DadosPagamentoInvalidosError("Chave Pix telefone inválida.")

    @staticmethod
    def _extrair_aleatoria(chave: str) -> str:
        if not _REGEX_UUID.match(chave):
            raise DadosPagamentoInvalidosError(
                "Chave Pix aleatória deve estar no formato UUID."
            )
        return chave.lower()

    def validar(self, data_referencia: date) -> None:
        # Chave já validada na construção; não há expiração temporal prévia.
        _ = data_referencia

    def calcular_valores(self, valor_base: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        valor_base = _arredondar_moeda(valor_base)
        desconto = _arredondar_moeda(valor_base * self.desconto_percentual)
        valor_final = valor_base - desconto
        return desconto, Decimal("0.00"), valor_final

    def processar(self, pedido: Pedido, agora: datetime) -> Pagamento:
        self.validar(agora.date())
        desconto, juros, valor_final = self.calcular_valores(pedido.valor_total)
        codigo_transacao = f"PIX-{uuid.uuid4().hex[:16].upper()}"

        chave_exibicao = (
            f"***{self._chave_normalizada[3:9]}**"
            if self._tipo_resolvido == TipoChavePix.CPF
            else self._chave_normalizada
        )
        detalhes = {
            "tipo_chave": self._tipo_resolvido.value,
            "chave_pix": chave_exibicao,
            "desconto_percentual": f"{self.desconto_percentual * 100:.2f}%",
        }
        return Pagamento(
            pedido_id=pedido.id,
            metodo=self.tipo,
            status=StatusPagamento.APROVADO,
            valor_original=pedido.valor_total,
            desconto=desconto,
            juros=juros,
            valor_final=valor_final,
            criado_em=agora,
            codigo_transacao=codigo_transacao,
            confirmado_em=agora,
            detalhes=detalhes,
        )


@dataclass
class PagamentoBoleto(MetodoPagamento):
    dias_vencimento: int = 3
    data_vencimento: date | None = None
    codigo_banco: str = "001"

    def __post_init__(self) -> None:
        if (
            not isinstance(self.dias_vencimento, int)
            or isinstance(self.dias_vencimento, bool)
            or self.dias_vencimento < 1
        ):
            raise DadosPagamentoInvalidosError("Prazo do boleto deve ser >= 1 dia.")
        if not isinstance(self.codigo_banco, str) or not re.match(
            r"^\d{3}$", self.codigo_banco.strip()
        ):
            raise DadosPagamentoInvalidosError("Código do banco deve possuir 3 dígitos.")
        self.codigo_banco = self.codigo_banco.strip()

        if self.data_vencimento is not None:
            if isinstance(self.data_vencimento, datetime):
                self.data_vencimento = self.data_vencimento.date()
            elif not isinstance(self.data_vencimento, date):
                raise DadosPagamentoInvalidosError("Data de vencimento do boleto inválida.")

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.BOLETO

    def _resolver_vencimento(self, data_referencia: date) -> date:
        if self.data_vencimento is not None:
            return self.data_vencimento
        return data_referencia + timedelta(days=self.dias_vencimento)

    def validar(self, data_referencia: date) -> None:
        vencimento = self._resolver_vencimento(data_referencia)
        if vencimento < data_referencia:
            raise DadosPagamentoInvalidosError(
                f"Não é possível emitir boleto com vencimento no passado ({vencimento.isoformat()})."
            )

    def calcular_valores(self, valor_base: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        valor_base = _arredondar_moeda(valor_base)
        return Decimal("0.00"), Decimal("0.00"), valor_base

    def _gerar_codigos_boleto(
        self, valor: Decimal, vencimento: date
    ) -> tuple[str, str]:
        centavos = int((valor * 100).to_integral_value(rounding=ROUND_HALF_UP))
        if centavos > 9_999_999_999:
            raise RegraPagamentoError("Valor excede o limite suportado para boleto bancário.")

        data_reset = date(2025, 2, 22)
        if vencimento >= data_reset:
            fator = 1000 + (vencimento - data_reset).days
        else:
            fator = (vencimento - date(1997, 10, 7)).days

        fator_str = f"{fator % 10000:04d}"
        valor_str = f"{centavos:010d}"
        campo_livre = f"{secrets.randbelow(10**25):025d}"
        moeda = "9"

        sem_dv = f"{self.codigo_banco}{moeda}{fator_str}{valor_str}{campo_livre}"
        dv_geral = _modulo_11_boleto(sem_dv)
        codigo_barras = (
            f"{self.codigo_banco}{moeda}{dv_geral}{fator_str}{valor_str}{campo_livre}"
        )

        base1 = codigo_barras[0:4] + codigo_barras[19:24]
        campo1 = base1 + str(_modulo_10(base1))

        base2 = codigo_barras[24:34]
        campo2 = base2 + str(_modulo_10(base2))

        base3 = codigo_barras[34:44]
        campo3 = base3 + str(_modulo_10(base3))

        campo4 = codigo_barras[4]
        campo5 = codigo_barras[5:19]

        linha_digitavel = (
            f"{campo1[:5]}.{campo1[5:]} "
            f"{campo2[:5]}.{campo2[5:]} "
            f"{campo3[:5]}.{campo3[5:]} "
            f"{campo4} {campo5}"
        )
        return codigo_barras, linha_digitavel

    def processar(self, pedido: Pedido, agora: datetime) -> Pagamento:
        self.validar(agora.date())
        vencimento = self._resolver_vencimento(agora.date())
        desconto, juros, valor_final = self.calcular_valores(pedido.valor_total)
        codigo_barras, linha_digitavel = self._gerar_codigos_boleto(
            valor_final, vencimento
        )

        detalhes = {
            "codigo_barras": codigo_barras,
            "linha_digitavel": linha_digitavel,
            "data_vencimento": vencimento.isoformat(),
            "banco": self.codigo_banco,
        }
        return Pagamento(
            pedido_id=pedido.id,
            metodo=self.tipo,
            status=StatusPagamento.PENDENTE,
            valor_original=pedido.valor_total,
            desconto=desconto,
            juros=juros,
            valor_final=valor_final,
            criado_em=agora,
            codigo_transacao=None,
            confirmado_em=None,
            detalhes=detalhes,
        )


# ---------------------------------------------------------------------------
# Processador de Pedidos e Pagamentos
# ---------------------------------------------------------------------------


class ProcessadorPedidos:
    """Fachada responsável pelo fluxo completo de pedidos, pagamentos e envio."""

    def __init__(self, relogio: Callable[[], datetime] | None = None) -> None:
        self._pedidos: dict[str, Pedido] = {}
        self._relogio = relogio or (lambda: datetime.now(timezone.utc))

    def _agora(self) -> datetime:
        return self._relogio()

    def criar_pedido(
        self,
        cliente: Cliente,
        itens: list[ItemPedido] | tuple[ItemPedido, ...],
        pedido_id: str | None = None,
    ) -> Pedido:
        if pedido_id is not None and pedido_id.strip() in self._pedidos:
            raise PedidoInvalidoError(
                f"Já existe um pedido cadastrado com o ID '{pedido_id.strip()}'."
            )
        pedido = Pedido(
            cliente=cliente,
            itens=itens,
            pedido_id=pedido_id,
            criado_em=self._agora(),
        )
        self._pedidos[pedido.id] = pedido
        return pedido

    def obter_pedido(self, pedido_id: str) -> Pedido:
        if not isinstance(pedido_id, str) or pedido_id not in self._pedidos:
            raise PedidoNaoEncontradoError(f"Pedido '{pedido_id}' não encontrado.")
        return self._pedidos[pedido_id]

    def listar_pedidos(self) -> tuple[Pedido, ...]:
        return tuple(self._pedidos.values())

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo: MetodoPagamento,
    ) -> Pagamento:
        pedido = self.obter_pedido(pedido_id)
        if not isinstance(metodo, MetodoPagamento):
            raise DadosPagamentoInvalidosError("Método de pagamento inválido.")
        if pedido.estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(
                pedido.estado,
                EstadoPedido.PAGO,
                f"Pedido '{pedido.id}' não pode ser pago no estado '{pedido.estado.value}'.",
            )

        agora = self._agora()
        pagamento_atual = pedido.pagamento
        if pagamento_atual is not None and pagamento_atual.status == StatusPagamento.PENDENTE:
            vencimento_str = pagamento_atual.detalhes.get("data_vencimento")
            if vencimento_str and agora.date() > date.fromisoformat(vencimento_str):
                pagamento_atual.marcar_expirado(agora)
            else:
                raise RegraPagamentoError(
                    f"Pedido '{pedido.id}' já possui um pagamento em aberto aguardando compensação."
                )

        pagamento = metodo.processar(pedido, agora)
        pedido.registrar_pagamento(pagamento)

        if pagamento.status == StatusPagamento.APROVADO:
            pedido.transicionar_para(
                EstadoPedido.PAGO,
                observacao=(
                    f"Pagamento aprovado via {metodo.tipo.value} "
                    f"(Transação: {pagamento.codigo_transacao})."
                ),
                data_hora=agora,
            )

        return pagamento

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        data_compensacao: date | None = None,
    ) -> Pagamento:
        pedido = self.obter_pedido(pedido_id)
        if pedido.estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(
                pedido.estado,
                EstadoPedido.PAGO,
                f"Não é possível liquidar boleto de pedido no estado '{pedido.estado.value}'.",
            )

        pagamento = pedido.pagamento
        if pagamento is None or pagamento.metodo != TipoMetodoPagamento.BOLETO:
            raise RegraPagamentoError(
                f"Pedido '{pedido.id}' não possui pagamento por boleto registrado."
            )
        if pagamento.status != StatusPagamento.PENDENTE:
            raise RegraPagamentoError(
                f"Boleto do pedido '{pedido.id}' não está pendente (status: '{pagamento.status.value}')."
            )

        agora = self._agora()
        data_liq = data_compensacao if data_compensacao is not None else agora.date()
        if isinstance(data_liq, datetime):
            data_liq = data_liq.date()

        if data_liq < pagamento.criado_em.date():
            raise RegraPagamentoError(
                "Data de compensação não pode ser anterior à emissão do boleto."
            )

        data_vencimento = date.fromisoformat(pagamento.detalhes["data_vencimento"])
        if data_liq > data_vencimento:
            pagamento.marcar_expirado(agora)
            raise BoletoVencidoError(
                f"Boleto vencido em {data_vencimento.isoformat()}; "
                f"liquidação recusada em {data_liq.isoformat()}."
            )

        codigo_transacao = f"BOL-{uuid.uuid4().hex[:12].upper()}"
        pagamento.aprovar(
            codigo_transacao=codigo_transacao,
            confirmado_em=agora,
            detalhes_extras={"data_compensacao": data_liq.isoformat()},
        )
        pedido.transicionar_para(
            EstadoPedido.PAGO,
            observacao=(
                f"Boleto compensado em {data_liq.isoformat()} "
                f"(Transação: {codigo_transacao})."
            ),
            data_hora=agora,
        )
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        transportadora: str | None = None,
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        pedido.registrar_despacho(
            codigo_rastreamento=codigo_rastreamento,
            transportadora=transportadora,
            data_hora=self._agora(),
        )
        return pedido

    def cancelar_pedido(self, pedido_id: str, motivo: str = "") -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        if not pedido.pode_transicionar_para(EstadoPedido.CANCELADO):
            raise TransicaoEstadoInvalidaError(
                pedido.estado,
                EstadoPedido.CANCELADO,
                f"Não é possível cancelar pedido '{pedido.id}' no estado '{pedido.estado.value}'.",
            )

        agora = self._agora()
        motivo_limpo = (motivo or "").strip() or "Cancelamento solicitado pelo operador."

        if pedido.estado == EstadoPedido.CRIADO:
            if (
                pedido.pagamento is not None
                and pedido.pagamento.status == StatusPagamento.PENDENTE
            ):
                pedido.pagamento.cancelar(agora, motivo_limpo)
            observacao = f"Pedido cancelado antes do pagamento. Motivo: {motivo_limpo}"
        else:
            # EstadoPedido.PAGO -> aciona lógica obrigatória de estorno
            pagamento = pedido.pagamento
            if pagamento is None or pagamento.status != StatusPagamento.APROVADO:
                raise RegraPagamentoError(
                    f"Pedido '{pedido.id}' está PAGO sem pagamento aprovado passível de estorno."
                )
            codigo_estorno = f"EST-{uuid.uuid4().hex[:12].upper()}"
            pagamento.estornar(
                codigo_estorno=codigo_estorno,
                estornado_em=agora,
                motivo=motivo_limpo,
            )
            observacao = (
                f"Pedido cancelado após pagamento. Estorno {codigo_estorno} de "
                f"R$ {pagamento.valor_final:.2f} via {pagamento.metodo.value}. "
                f"Motivo: {motivo_limpo}"
            )

        pedido.transicionar_para(
            EstadoPedido.CANCELADO,
            observacao=observacao,
            data_hora=agora,
        )
        return pedido

    def consultar_resumo_pedido(self, pedido_id: str) -> dict[str, Any]:
        pedido = self.obter_pedido(pedido_id)
        return {
            "pedido_id": pedido.id,
            "estado_atual": pedido.estado.value,
            "criado_em": pedido.criado_em.isoformat(),
            "cliente": pedido.cliente.para_dict(),
            "itens": [item.para_dict() for item in pedido.itens],
            "valor_total_itens": f"{pedido.valor_total:.2f}",
            "pagamento": pedido.pagamento.para_dict() if pedido.pagamento else None,
            "envio": (
                {
                    "codigo_rastreamento": pedido.codigo_rastreamento,
                    "transportadora": pedido.transportadora,
                }
                if pedido.codigo_rastreamento
                else None
            ),
            "historico_estados": [t.para_dict() for t in pedido.historico],
        }


# ---------------------------------------------------------------------------
# Demonstração de Uso
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    import json

    data_base = datetime(2026, 5, 10, 14, 0, tzinfo=timezone.utc)
    processador = ProcessadorPedidos(relogio=lambda: data_base)

    cliente = Cliente(
        nome="Ana Silva",
        email="ana.silva@exemplo.com",
        documento="52998224725",
    )

    # 1. Fluxo Cartão de Crédito com juros + Despacho + Bloqueio de transição inválida
    pedido_cc = processador.criar_pedido(
        cliente=cliente,
        itens=[ItemPedido("Monitor 27\"", 1, Decimal("1200.00"))],
    )
    pag_cc = processador.processar_pagamento(
        pedido_cc.id,
        PagamentoCartaoCredito(
            numero_cartao="4532 0151 1283 0366",
            validade="12/2029",
            cvv="321",
            titular="ANA SILVA",
            parcelas=5,
        ),
    )
    assert pag_cc.status == StatusPagamento.APROVADO
    assert pag_cc.juros > Decimal("0.00")
    processador.despachar_pedido(pedido_cc.id, "BR987654321BR", "Correios")

    try:
        processador.cancelar_pedido(pedido_cc.id, "Desistência tardia")
    except TransicaoEstadoInvalidaError as erro:
        print(f"[Bloqueio esperado] {erro}")

    # 2. Fluxo Pix com desconto + Cancelamento com estorno
    pedido_pix = processador.criar_pedido(
        cliente=cliente,
        itens=[ItemPedido("Teclado Mecânico", 2, Decimal("250.00"))],
    )
    pag_pix = processador.processar_pagamento(
        pedido_pix.id,
        PagamentoPix(chave_pix="52998224725"),
    )
    assert pag_pix.valor_final == Decimal("475.00")
    processador.cancelar_pedido(pedido_pix.id, "Cliente alterou o endereço")
    assert pedido_pix.estado == EstadoPedido.CANCELADO
    assert pedido_pix.pagamento and pedido_pix.pagamento.status == StatusPagamento.ESTORNADO

    # 3. Fluxo Boleto pendente -> compensação dentro do vencimento -> despacho
    pedido_bol = processador.criar_pedido(
        cliente=cliente,
        itens=[ItemPedido("Mouse Sem Fio", 1, Decimal("180.00"))],
    )
    pag_bol = processador.processar_pagamento(pedido_bol.id, PagamentoBoleto(dias_vencimento=3))
    assert pedido_bol.estado == EstadoPedido.CRIADO
    assert pag_bol.status == StatusPagamento.PENDENTE

    try:
        processador.despachar_pedido(pedido_bol.id, "TRK0001")
    except TransicaoEstadoInvalidaError as erro:
        print(f"[Bloqueio esperado] {erro}")

    processador.confirmar_compensacao_boleto(pedido_bol.id, data_compensacao=date(2026, 5, 12))
    processador.despachar_pedido(pedido_bol.id, "TRK0001", "Loggi")

    print("\nResumo do pedido pago via Cartão:")
    print(json.dumps(processador.consultar_resumo_pedido(pedido_cc.id), indent=2, ensure_ascii=False))
