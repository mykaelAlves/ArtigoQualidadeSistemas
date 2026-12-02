from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import hashlib
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union
import uuid


# =============================================================================
# Utilitários Monetários e Temporais
# =============================================================================

_CENTAVOS = Decimal("0.01")


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _para_decimal(
    valor: Union[Decimal, int, float, str],
    nome_campo: str = "valor",
) -> Decimal:
    if isinstance(valor, bool):
        raise ValueError(f"O campo '{nome_campo}' não aceita valores booleanos.")
    try:
        if isinstance(valor, Decimal):
            resultado = valor
        elif isinstance(valor, int):
            resultado = Decimal(valor)
        elif isinstance(valor, float):
            resultado = Decimal(str(valor))
        elif isinstance(valor, str):
            texto = valor.strip()
            if not texto:
                raise ValueError(f"O campo '{nome_campo}' não pode ser vazio.")
            resultado = Decimal(texto)
        else:
            raise ValueError(
                f"Tipo inválido para '{nome_campo}': {type(valor).__name__}."
            )
    except InvalidOperation as exc:
        raise ValueError(
            f"Valor numérico inválido para '{nome_campo}': {valor!r}."
        ) from exc

    if not resultado.is_finite():
        raise ValueError(f"O campo '{nome_campo}' deve ser um número finito.")
    return resultado


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


# =============================================================================
# Hierarquia de Exceções
# =============================================================================


class SistemaPedidosError(Exception):
    """Exceção base para erros no sistema de pedidos e pagamentos."""


class PedidoError(SistemaPedidosError):
    """Exceção base para erros relacionados a pedidos."""


class PedidoNaoEncontradoError(PedidoError):
    """Lançada quando um pedido não é localizado pelo identificador."""


class PedidoInvalidoError(PedidoError):
    """Lançada quando dados estruturais de um pedido ou item são inválidos."""


class TransicaoEstadoInvalidaError(PedidoError):
    """Lançada ao tentar executar uma transição de estado proibida."""

    def __init__(
        self,
        estado_atual: "EstadoPedido",
        estado_destino: "EstadoPedido",
        mensagem: Optional[str] = None,
    ) -> None:
        self.estado_atual = estado_atual
        self.estado_destino = estado_destino
        texto = mensagem or (
            f"Transição de estado inválida: '{estado_atual.value}' -> '{estado_destino.value}'."
        )
        super().__init__(texto)


class OperacaoPedidoInvalidaError(PedidoError):
    """Lançada quando uma operação não é permitida no contexto atual do pedido."""


class PagamentoError(SistemaPedidosError):
    """Exceção base para erros relacionados a pagamentos."""


class DadosPagamentoInvalidosError(PagamentoError):
    """Lançada quando os dados de um método de pagamento são inválidos."""


class CartaoInvalidoError(DadosPagamentoInvalidosError):
    """Lançada quando dados do cartão (Luhn, validade, CVV ou titular) são inválidos."""


class ParcelamentoInvalidoError(DadosPagamentoInvalidosError):
    """Lançada quando o parcelamento excede limites ou fica abaixo do valor mínimo."""


class ChavePixInvalidaError(DadosPagamentoInvalidosError):
    """Lançada quando a chave Pix informada não corresponde a um formato válido."""


class BoletoInvalidoError(DadosPagamentoInvalidosError):
    """Lançada quando os parâmetros de emissão do boleto são inválidos."""


class BoletoVencidoError(PagamentoError):
    """Lançada ao tentar liquidar um boleto após a data de vencimento."""


class CompensacaoPagamentoError(PagamentoError):
    """Lançada quando a confirmação de compensação não pode ser concluída."""


class EstornoError(PagamentoError):
    """Lançada quando ocorre falha ao executar o estorno de um pagamento."""


# =============================================================================
# Máquina de Estados e Estrutura do Pedido
# =============================================================================


class EstadoPedido(str, Enum):
    """Estados possíveis de um pedido na máquina de estados."""

    CRIADO = "CRIADO"
    PAGO = "PAGO"
    ENVIADO = "ENVIADO"
    CANCELADO = "CANCELADO"


@dataclass(frozen=True)
class TransicaoEstado:
    """Registro imutável de uma transição de estado do pedido."""

    estado_anterior: Optional[EstadoPedido]
    novo_estado: EstadoPedido
    data_hora: datetime
    observacao: str

    def para_dict(self) -> Dict[str, Any]:
        return {
            "estado_anterior": (
                self.estado_anterior.value if self.estado_anterior is not None else None
            ),
            "novo_estado": self.novo_estado.value,
            "data_hora": self.data_hora.isoformat(),
            "observacao": self.observacao,
        }


class MaquinaEstadoPedido:
    """Máquina de estados estrita que governa as transições permitidas."""

    TRANSICOES_VALIDAS: Dict[EstadoPedido, frozenset[EstadoPedido]] = {
        EstadoPedido.CRIADO: frozenset({EstadoPedido.PAGO, EstadoPedido.CANCELADO}),
        EstadoPedido.PAGO: frozenset({EstadoPedido.ENVIADO, EstadoPedido.CANCELADO}),
        EstadoPedido.ENVIADO: frozenset(),
        EstadoPedido.CANCELADO: frozenset(),
    }

    @classmethod
    def pode_transicionar(cls, origem: EstadoPedido, destino: EstadoPedido) -> bool:
        return destino in cls.TRANSICOES_VALIDAS.get(origem, frozenset())

    @classmethod
    def validar_transicao(cls, origem: EstadoPedido, destino: EstadoPedido) -> None:
        if not cls.pode_transicionar(origem, destino):
            raise TransicaoEstadoInvalidaError(origem, destino)


@dataclass(frozen=True)
class Cliente:
    """Representação do cliente associado ao pedido."""

    nome: str
    email: str = ""
    documento: str = ""
    id: str = field(default_factory=lambda: f"CLI-{uuid.uuid4().hex[:8].upper()}")

    def __post_init__(self) -> None:
        if not isinstance(self.nome, str) or not self.nome.strip():
            raise PedidoInvalidoError("O nome do cliente é obrigatório.")
        object.__setattr__(self, "nome", self.nome.strip())

        email_limpo = self.email.strip() if isinstance(self.email, str) else ""
        doc_limpo = self.documento.strip() if isinstance(self.documento, str) else ""
        id_limpo = self.id.strip() if isinstance(self.id, str) and self.id.strip() else ""
        if not id_limpo:
            raise PedidoInvalidoError("O identificador do cliente não pode ser vazio.")

        object.__setattr__(self, "email", email_limpo)
        object.__setattr__(self, "documento", doc_limpo)
        object.__setattr__(self, "id", id_limpo)

    def para_dict(self) -> Dict[str, str]:
        return {
            "id": self.id,
            "nome": self.nome,
            "documento": self.documento,
            "email": self.email,
        }


@dataclass(frozen=True)
class ItemPedido:
    """Item individual que compõe um pedido."""

    produto: str
    quantidade: int
    preco_unitario: Decimal

    def __post_init__(self) -> None:
        if not isinstance(self.produto, str) or not self.produto.strip():
            raise PedidoInvalidoError("O nome do produto é obrigatório.")
        object.__setattr__(self, "produto", self.produto.strip())

        if (
            isinstance(self.quantidade, bool)
            or not isinstance(self.quantidade, int)
            or self.quantidade <= 0
        ):
            raise PedidoInvalidoError(
                "A quantidade do item deve ser um número inteiro positivo."
            )

        try:
            preco = _para_decimal(self.preco_unitario, "preco_unitario")
        except ValueError as exc:
            raise PedidoInvalidoError(str(exc)) from exc

        preco_arredondado = _arredondar_moeda(preco)
        if preco_arredondado <= Decimal("0"):
            raise PedidoInvalidoError(
                "O preço unitário do item deve ser maior que zero."
            )
        object.__setattr__(self, "preco_unitario", preco_arredondado)

    @property
    def subtotal(self) -> Decimal:
        return _arredondar_moeda(self.preco_unitario * self.quantidade)

    def para_dict(self) -> Dict[str, Any]:
        return {
            "produto": self.produto,
            "quantidade": self.quantidade,
            "preco_unitario": self.preco_unitario,
            "subtotal": self.subtotal,
        }


@dataclass(frozen=True)
class DadosEnvio:
    """Informações logísticas do despacho do pedido."""

    codigo_rastreamento: str
    data_despacho: datetime
    transportadora: Optional[str] = None

    def para_dict(self) -> Dict[str, Any]:
        return {
            "codigo_rastreamento": self.codigo_rastreamento,
            "transportadora": self.transportadora,
            "data_despacho": self.data_despacho.isoformat(),
        }


# =============================================================================
# Estruturas e Métodos de Pagamento
# =============================================================================


class TipoMetodoPagamento(str, Enum):
    CARTAO_CREDITO = "CARTAO_CREDITO"
    PIX = "PIX"
    BOLETO = "BOLETO"


class StatusPagamento(str, Enum):
    PENDENTE = "PENDENTE"
    APROVADO = "APROVADO"
    RECUSADO = "RECUSADO"
    EXPIRADO = "EXPIRADO"
    CANCELADO = "CANCELADO"
    ESTORNADO = "ESTORNADO"


@dataclass(frozen=True)
class ResultadoEstorno:
    """Registro de estorno executado após cancelamento de pedido pago."""

    codigo_estorno: str
    valor_estornado: Decimal
    data_estorno: datetime
    motivo: str
    observacao: str

    def para_dict(self) -> Dict[str, Any]:
        return {
            "codigo_estorno": self.codigo_estorno,
            "valor_estornado": self.valor_estornado,
            "data_estorno": self.data_estorno.isoformat(),
            "motivo": self.motivo,
            "observacao": self.observacao,
        }


@dataclass
class Pagamento:
    """Registro transacional de um pagamento associado a um pedido."""

    id: str
    metodo: TipoMetodoPagamento
    valor_original: Decimal
    desconto: Decimal
    acrescimo_juros: Decimal
    valor_final: Decimal
    status: StatusPagamento
    criado_em: datetime
    detalhes: Dict[str, Any]
    codigo_transacao: Optional[str] = None
    data_confirmacao: Optional[datetime] = None
    data_vencimento: Optional[date] = None
    estorno: Optional[ResultadoEstorno] = None
    _metodo_instancia: Optional["MetodoPagamento"] = field(
        default=None, repr=False, compare=False
    )

    @property
    def metodo_instancia(self) -> Optional["MetodoPagamento"]:
        return self._metodo_instancia

    def para_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "metodo": self.metodo.value,
            "status": self.status.value,
            "valor_original": self.valor_original,
            "desconto": self.desconto,
            "acrescimo_juros": self.acrescimo_juros,
            "valor_final": self.valor_final,
            "codigo_transacao": self.codigo_transacao,
            "criado_em": self.criado_em.isoformat(),
            "data_confirmacao": (
                self.data_confirmacao.isoformat() if self.data_confirmacao else None
            ),
            "data_vencimento": (
                self.data_vencimento.isoformat() if self.data_vencimento else None
            ),
            "detalhes": dict(self.detalhes),
            "estorno": self.estorno.para_dict() if self.estorno else None,
        }


class MetodoPagamento(ABC):
    """Contrato abstrato para estratégias de processamento de pagamento."""

    tipo: TipoMetodoPagamento

    @abstractmethod
    def validar(
        self,
        valor_original: Decimal,
        data_referencia: Optional[date] = None,
    ) -> None:
        """Valida regras e dados específicos do método de pagamento."""

    @abstractmethod
    def processar(
        self,
        pedido: "Pedido",
        data_referencia: Optional[date] = None,
    ) -> Pagamento:
        """Inicia ou processa o pagamento para o pedido informado."""

    @abstractmethod
    def estornar(self, pagamento: Pagamento, motivo: str) -> ResultadoEstorno:
        """Executa o estorno de um pagamento previamente aprovado."""


@dataclass(frozen=True)
class DadosCartao:
    """Dados do cartão de crédito fornecidos pelo comprador."""

    numero: str
    nome_titular: str
    validade: str  # Formato MM/AA ou MM/AAAA
    cvv: str


class PagamentoCartaoCredito(MetodoPagamento):
    """Pagamento por cartão de crédito com Luhn, validade, CVV e parcelamento."""

    tipo = TipoMetodoPagamento.CARTAO_CREDITO
    _PADRAO_VALIDADE = re.compile(r"^(0[1-9]|1[0-2])/(\d{2}|\d{4})$")
    _PADRAO_CVV = re.compile(r"^\d{3,4}$")

    def __init__(
        self,
        dados_cartao: DadosCartao,
        parcelas: int = 1,
        max_parcelas: int = 12,
        valor_minimo_parcela: Union[Decimal, int, float, str] = Decimal("20.00"),
        parcelas_sem_juros: int = 3,
        taxa_juros_mensal: Union[Decimal, int, float, str] = Decimal("0.02"),
    ) -> None:
        self.dados_cartao = dados_cartao
        self.parcelas = parcelas
        self.max_parcelas = max_parcelas
        self.valor_minimo_parcela = valor_minimo_parcela
        self.parcelas_sem_juros = parcelas_sem_juros
        self.taxa_juros_mensal = taxa_juros_mensal

    @staticmethod
    def _limpar_numero_cartao(numero: str) -> str:
        if not isinstance(numero, str):
            raise CartaoInvalidoError("Número do cartão deve ser uma string.")
        return re.sub(r"[\s-]", "", numero.strip())

    @staticmethod
    def verificar_luhn(numero_limpo: str) -> bool:
        if not re.fullmatch(r"\d{13,19}", numero_limpo):
            return False
        if len(set(numero_limpo)) == 1 and numero_limpo[0] == "0":
            return False

        soma = 0
        for indice, caractere in enumerate(reversed(numero_limpo)):
            digito = int(caractere)
            if indice % 2 == 1:
                digito *= 2
                if digito > 9:
                    digito -= 9
            soma += digito
        return soma % 10 == 0

    @classmethod
    def _validar_validade(cls, validade: str, referencia: date) -> Tuple[int, int]:
        if not isinstance(validade, str):
            raise CartaoInvalidoError("Data de validade do cartão deve ser uma string.")
        correspondencia = cls._PADRAO_VALIDADE.fullmatch(validade.strip())
        if not correspondencia:
            raise CartaoInvalidoError(
                "Data de validade inválida. Utilize o formato MM/AA ou MM/AAAA."
            )
        mes = int(correspondencia.group(1))
        ano_str = correspondencia.group(2)
        ano = 2000 + int(ano_str) if len(ano_str) == 2 else int(ano_str)

        if (ano, mes) < (referencia.year, referencia.month):
            raise CartaoInvalidoError(
                f"Cartão de crédito vencido ({mes:02d}/{ano})."
            )
        return mes, ano

    @staticmethod
    def _mascarar_cartao(numero_limpo: str) -> str:
        return f"**** **** **** {numero_limpo[-4:]}"

    def _normalizar_parametros_parcelamento(
        self,
    ) -> Tuple[int, Decimal, int, Decimal]:
        if (
            isinstance(self.max_parcelas, bool)
            or not isinstance(self.max_parcelas, int)
            or self.max_parcelas < 1
        ):
            raise ParcelamentoInvalidoError(
                "O limite máximo de parcelas deve ser um inteiro >= 1."
            )
        if (
            isinstance(self.parcelas_sem_juros, bool)
            or not isinstance(self.parcelas_sem_juros, int)
            or self.parcelas_sem_juros < 1
        ):
            raise ParcelamentoInvalidoError(
                "A quantidade de parcelas sem juros deve ser um inteiro >= 1."
            )

        try:
            minimo_parcela = _arredondar_moeda(
                _para_decimal(self.valor_minimo_parcela, "valor_minimo_parcela")
            )
            taxa_juros = _para_decimal(self.taxa_juros_mensal, "taxa_juros_mensal")
        except ValueError as exc:
            raise ParcelamentoInvalidoError(str(exc)) from exc

        if minimo_parcela <= Decimal("0"):
            raise ParcelamentoInvalidoError(
                "O valor mínimo por parcela deve ser maior que zero."
            )
        if taxa_juros < Decimal("0"):
            raise ParcelamentoInvalidoError(
                "A taxa de juros mensal não pode ser negativa."
            )

        return self.max_parcelas, minimo_parcela, self.parcelas_sem_juros, taxa_juros

    def calcular_totais(
        self,
        valor_original: Decimal,
    ) -> Tuple[Decimal, Decimal, Decimal, Decimal]:
        """Retorna (valor_final, juros, valor_parcela, taxa_aplicada)."""
        max_parcelas, minimo_parcela, sem_juros, taxa_juros = (
            self._normalizar_parametros_parcelamento()
        )
        if (
            isinstance(self.parcelas, bool)
            or not isinstance(self.parcelas, int)
            or not (1 <= self.parcelas <= max_parcelas)
        ):
            raise ParcelamentoInvalidoError(
                f"Número de parcelas inválido ({self.parcelas}). "
                f"Permitido de 1 até {max_parcelas}x."
            )

        base = _arredondar_moeda(valor_original)
        if self.parcelas <= sem_juros or taxa_juros == Decimal("0"):
            valor_final = base
            taxa_aplicada = Decimal("0.00")
        else:
            fator = (Decimal("1") + taxa_juros) ** self.parcelas
            valor_final = _arredondar_moeda(base * fator)
            taxa_aplicada = taxa_juros

        juros = valor_final - base
        valor_parcela = _arredondar_moeda(valor_final / self.parcelas)

        if self.parcelas > 1 and valor_parcela < minimo_parcela:
            raise ParcelamentoInvalidoError(
                f"Valor da parcela (R$ {valor_parcela}) é inferior ao mínimo "
                f"permitido de R$ {minimo_parcela} para compras parceladas."
            )

        return valor_final, juros, valor_parcela, taxa_aplicada

    def validar(
        self,
        valor_original: Decimal,
        data_referencia: Optional[date] = None,
    ) -> None:
        if not isinstance(self.dados_cartao, DadosCartao):
            raise CartaoInvalidoError("Dados do cartão de crédito inválidos.")

        numero_limpo = self._limpar_numero_cartao(self.dados_cartao.numero)
        if not self.verificar_luhn(numero_limpo):
            raise CartaoInvalidoError(
                "Número do cartão inválido (falha na verificação de dígitos/Luhn)."
            )

        if (
            not isinstance(self.dados_cartao.nome_titular, str)
            or len(self.dados_cartao.nome_titular.strip()) < 2
        ):
            raise CartaoInvalidoError("Nome do titular do cartão é obrigatório.")

        referencia = data_referencia or date.today()
        self._validar_validade(self.dados_cartao.validade, referencia)

        if not isinstance(
            self.dados_cartao.cvv, str
        ) or not self._PADRAO_CVV.fullmatch(self.dados_cartao.cvv.strip()):
            raise CartaoInvalidoError(
                "CVV inválido. Deve conter exatamente 3 ou 4 dígitos numéricos."
            )

        self.calcular_totais(valor_original)

    def processar(
        self,
        pedido: "Pedido",
        data_referencia: Optional[date] = None,
    ) -> Pagamento:
        self.validar(pedido.valor_total, data_referencia=data_referencia)
        referencia = data_referencia or date.today()
        numero_limpo = self._limpar_numero_cartao(self.dados_cartao.numero)
        mes, ano = self._validar_validade(self.dados_cartao.validade, referencia)
        valor_final, juros, valor_parcela, taxa_aplicada = self.calcular_totais(
            pedido.valor_total
        )

        agora = _agora_utc()
        codigo_transacao = f"CC-{uuid.uuid4().hex[:12].upper()}"
        return Pagamento(
            id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            metodo=self.tipo,
            valor_original=pedido.valor_total,
            desconto=Decimal("0.00"),
            acrescimo_juros=juros,
            valor_final=valor_final,
            status=StatusPagamento.APROVADO,
            criado_em=agora,
            codigo_transacao=codigo_transacao,
            data_confirmacao=agora,
            detalhes={
                "cartao_mascarado": self._mascarar_cartao(numero_limpo),
                "titular": self.dados_cartao.nome_titular.strip(),
                "validade": f"{mes:02d}/{ano}",
                "parcelas": self.parcelas,
                "valor_parcela": valor_parcela,
                "com_juros": juros > Decimal("0"),
                "taxa_juros_mensal": taxa_aplicada,
            },
            _metodo_instancia=self,
        )

    def estornar(self, pagamento: Pagamento, motivo: str) -> ResultadoEstorno:
        if pagamento.status != StatusPagamento.APROVADO:
            raise EstornoError(
                "Somente pagamentos aprovados no cartão podem ser estornados."
            )
        cartao_mascarado = pagamento.detalhes.get("cartao_mascarado", "N/A")
        return ResultadoEstorno(
            codigo_estorno=f"EST-CC-{uuid.uuid4().hex[:10].upper()}",
            valor_estornado=pagamento.valor_final,
            data_estorno=_agora_utc(),
            motivo=motivo,
            observacao=(
                f"Estorno integral enviado à operadora para o cartão {cartao_mascarado}."
            ),
        )


class TipoChavePix(str, Enum):
    CPF = "CPF"
    EMAIL = "EMAIL"
    TELEFONE = "TELEFONE"
    ALEATORIA = "ALEATORIA"


class PagamentoPix(MetodoPagamento):
    """Pagamento instantâneo via Pix com validação de chave e desconto à vista."""

    tipo = TipoMetodoPagamento.PIX
    _PADRAO_UUID = re.compile(
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )
    _PADRAO_EMAIL = re.compile(
        r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)*\.[a-zA-Z]{2,}$"
    )
    _PADRAO_TELEFONE_BR_LOCAL = re.compile(
        r"^\(([1-9]{2})\)\s?(?:(9\d{4})|(\d{4}))-?(\d{4})$"
    )
    _PADRAO_TELEFONE_BR_E164 = re.compile(r"^\+55[1-9]{2}(?:9\d{8}|\d{8})$")
    _PADRAO_TELEFONE_INTL_E164 = re.compile(r"^\+[1-9]\d{7,14}$")
    _PADRAO_CPF = re.compile(r"^(?:\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})$")

    def __init__(
        self,
        chave_pix: str,
        percentual_desconto: Union[Decimal, int, float, str] = Decimal("0.05"),
        tipo_chave: Optional[TipoChavePix] = None,
    ) -> None:
        self.chave_pix = chave_pix
        self.percentual_desconto = percentual_desconto
        self.tipo_chave = tipo_chave

    @classmethod
    def _validar_cpf(cls, valor: str) -> Optional[str]:
        if not cls._PADRAO_CPF.fullmatch(valor):
            return None
        digitos = re.sub(r"\D", "", valor)
        if len(digitos) != 11 or len(set(digitos)) == 1:
            return None

        soma1 = sum(int(digitos[i]) * (10 - i) for i in range(9))
        dv1 = (soma1 * 10) % 11
        if dv1 == 10:
            dv1 = 0
        if dv1 != int(digitos[9]):
            return None

        soma2 = sum(int(digitos[i]) * (11 - i) for i in range(10))
        dv2 = (soma2 * 10) % 11
        if dv2 == 10:
            dv2 = 0
        if dv2 != int(digitos[10]):
            return None

        return digitos

    @classmethod
    def _validar_email(cls, valor: str) -> Optional[str]:
        if len(valor) > 254 or ".." in valor:
            return None
        if not cls._PADRAO_EMAIL.fullmatch(valor):
            return None
        return valor.lower()

    @classmethod
    def _validar_telefone(cls, valor: str) -> Optional[str]:
        if valor.startswith("+"):
            compacto = re.sub(r"[\s()-]", "", valor)
            if compacto.startswith("+55"):
                return (
                    compacto
                    if cls._PADRAO_TELEFONE_BR_E164.fullmatch(compacto)
                    else None
                )
            return (
                compacto
                if cls._PADRAO_TELEFONE_INTL_E164.fullmatch(compacto)
                else None
            )

        correspondencia = cls._PADRAO_TELEFONE_BR_LOCAL.fullmatch(valor)
        if correspondencia:
            ddd = correspondencia.group(1)
            prefixo = correspondencia.group(2) or correspondencia.group(3)
            sufixo = correspondencia.group(4)
            return f"+55{ddd}{prefixo}{sufixo}"
        return None

    @classmethod
    def _validar_chave_aleatoria(cls, valor: str) -> Optional[str]:
        if not cls._PADRAO_UUID.fullmatch(valor):
            return None
        return valor.lower()

    @classmethod
    def identificar_e_validar_chave(
        cls,
        chave: str,
        tipo_esperado: Optional[TipoChavePix] = None,
    ) -> Tuple[TipoChavePix, str]:
        if not isinstance(chave, str) or not chave.strip():
            raise ChavePixInvalidaError("A chave Pix informada não pode ser vazia.")
        chave_limpa = chave.strip()

        validadores = {
            TipoChavePix.ALEATORIA: cls._validar_chave_aleatoria,
            TipoChavePix.EMAIL: cls._validar_email,
            TipoChavePix.TELEFONE: cls._validar_telefone,
            TipoChavePix.CPF: cls._validar_cpf,
        }

        if tipo_esperado is not None:
            if not isinstance(tipo_esperado, TipoChavePix):
                raise ChavePixInvalidaError("Tipo de chave Pix inválido.")
            normalizada = validadores[tipo_esperado](chave_limpa)
            if normalizada is None:
                raise ChavePixInvalidaError(
                    f"Chave Pix '{chave_limpa}' inválida para o tipo {tipo_esperado.value}."
                )
            return tipo_esperado, normalizada

        for tipo, validador in validadores.items():
            normalizada = validador(chave_limpa)
            if normalizada is not None:
                return tipo, normalizada

        raise ChavePixInvalidaError(
            f"Formato de chave Pix inválido: '{chave_limpa}'. "
            "Aceitos: CPF, e-mail, telefone (+55...) ou chave aleatória (UUID)."
        )

    def _calcular_valores(
        self,
        valor_original: Decimal,
    ) -> Tuple[Decimal, Decimal, Decimal]:
        try:
            percentual = _para_decimal(self.percentual_desconto, "percentual_desconto")
        except ValueError as exc:
            raise DadosPagamentoInvalidosError(str(exc)) from exc

        if percentual < Decimal("0") or percentual >= Decimal("1"):
            raise DadosPagamentoInvalidosError(
                "O percentual de desconto Pix deve estar entre 0 (inclusive) e 1 (exclusivo)."
            )

        base = _arredondar_moeda(valor_original)
        desconto = _arredondar_moeda(base * percentual)
        valor_final = base - desconto
        if valor_final <= Decimal("0"):
            raise DadosPagamentoInvalidosError(
                "O valor final após o desconto Pix deve ser maior que zero."
            )
        return valor_final, desconto, percentual

    def validar(
        self,
        valor_original: Decimal,
        data_referencia: Optional[date] = None,
    ) -> None:
        self.identificar_e_validar_chave(self.chave_pix, self.tipo_chave)
        self._calcular_valores(valor_original)

    def processar(
        self,
        pedido: "Pedido",
        data_referencia: Optional[date] = None,
    ) -> Pagamento:
        self.validar(pedido.valor_total, data_referencia=data_referencia)
        tipo_detectado, chave_normalizada = self.identificar_e_validar_chave(
            self.chave_pix, self.tipo_chave
        )
        valor_final, desconto, percentual = self._calcular_valores(pedido.valor_total)

        agora = _agora_utc()
        codigo_transacao = f"PIX-{uuid.uuid4().hex[:16].upper()}"
        return Pagamento(
            id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            metodo=self.tipo,
            valor_original=pedido.valor_total,
            desconto=desconto,
            acrescimo_juros=Decimal("0.00"),
            valor_final=valor_final,
            status=StatusPagamento.APROVADO,
            criado_em=agora,
            codigo_transacao=codigo_transacao,
            data_confirmacao=agora,
            detalhes={
                "tipo_chave": tipo_detectado.value,
                "chave_pix": chave_normalizada,
                "percentual_desconto": percentual,
            },
            _metodo_instancia=self,
        )

    def estornar(self, pagamento: Pagamento, motivo: str) -> ResultadoEstorno:
        if pagamento.status != StatusPagamento.APROVADO:
            raise EstornoError(
                "Somente pagamentos Pix confirmados podem ser estornados."
            )
        chave = pagamento.detalhes.get("chave_pix", "N/A")
        return ResultadoEstorno(
            codigo_estorno=f"EST-PIX-{uuid.uuid4().hex[:10].upper()}",
            valor_estornado=pagamento.valor_final,
            data_estorno=_agora_utc(),
            motivo=motivo,
            observacao=f"Devolução instantânea Pix executada para a chave {chave}.",
        )


class PagamentoBoleto(MetodoPagamento):
    """Pagamento por boleto bancário com compensação assíncrona e controle de vencimento."""

    tipo = TipoMetodoPagamento.BOLETO

    def __init__(
        self,
        dias_vencimento: int = 3,
        data_vencimento: Optional[date] = None,
        codigo_banco: str = "001",
    ) -> None:
        self.dias_vencimento = dias_vencimento
        self.data_vencimento = data_vencimento
        self.codigo_banco = codigo_banco

    @staticmethod
    def _modulo_10_febraban(numero: str) -> str:
        soma = 0
        multiplicador = 2
        for digito in reversed(numero):
            produto = int(digito) * multiplicador
            if produto > 9:
                produto = (produto // 10) + (produto % 10)
            soma += produto
            multiplicador = 1 if multiplicador == 2 else 2
        resto = soma % 10
        dv = 0 if resto == 0 else 10 - resto
        return str(dv)

    @staticmethod
    def _modulo_11_febraban(numero: str) -> str:
        soma = 0
        peso = 2
        for digito in reversed(numero):
            soma += int(digito) * peso
            peso = 2 if peso == 9 else peso + 1
        resto = soma % 11
        dv = 11 - resto
        if dv in (0, 10, 11):
            dv = 1
        return str(dv)

    def _calcular_vencimento(self, data_emissao: date) -> date:
        if self.data_vencimento is not None:
            if not isinstance(self.data_vencimento, date) or isinstance(
                self.data_vencimento, datetime
            ):
                raise BoletoInvalidoError("Data de vencimento do boleto inválida.")
            return self.data_vencimento
        return data_emissao + timedelta(days=self.dias_vencimento)

    def _gerar_codigos(
        self,
        pedido_id: str,
        valor: Decimal,
        vencimento: date,
    ) -> Tuple[str, str]:
        moeda = "9"
        data_base_2025 = date(2025, 2, 22)
        if vencimento >= data_base_2025:
            fator = 1000 + (vencimento - data_base_2025).days
        else:
            fator = max(0, (vencimento - date(1997, 10, 7)).days)
        fator_str = f"{fator % 10000:04d}"

        centavos = int((_arredondar_moeda(valor) * 100).to_integral_value())
        valor_str = f"{centavos:010d}"

        semente = f"{pedido_id}:{uuid.uuid4().hex}".encode("utf-8")
        digest = hashlib.sha256(semente).hexdigest()
        campo_livre = f"{int(digest, 16) % (10 ** 25):025d}"

        sem_dv = f"{self.codigo_banco}{moeda}{fator_str}{valor_str}{campo_livre}"
        dv_geral = self._modulo_11_febraban(sem_dv)
        codigo_barras = (
            f"{self.codigo_banco}{moeda}{dv_geral}{fator_str}{valor_str}{campo_livre}"
        )

        c1_base = f"{self.codigo_banco}{moeda}{campo_livre[0:5]}"
        c1 = f"{c1_base}{self._modulo_10_febraban(c1_base)}"

        c2_base = campo_livre[5:15]
        c2 = f"{c2_base}{self._modulo_10_febraban(c2_base)}"

        c3_base = campo_livre[15:25]
        c3 = f"{c3_base}{self._modulo_10_febraban(c3_base)}"

        linha_digitavel = (
            f"{c1[:5]}.{c1[5:]} "
            f"{c2[:5]}.{c2[5:]} "
            f"{c3[:5]}.{c3[5:]} "
            f"{dv_geral} {fator_str}{valor_str}"
        )
        return codigo_barras, linha_digitavel

    def validar(
        self,
        valor_original: Decimal,
        data_referencia: Optional[date] = None,
    ) -> None:
        if (
            isinstance(self.dias_vencimento, bool)
            or not isinstance(self.dias_vencimento, int)
            or self.dias_vencimento < 0
        ):
            raise BoletoInvalidoError(
                "A quantidade de dias para vencimento deve ser um inteiro >= 0."
            )
        if not isinstance(self.codigo_banco, str) or not re.fullmatch(
            r"\d{3}", self.codigo_banco
        ):
            raise BoletoInvalidoError(
                "O código do banco deve conter exatamente 3 dígitos numéricos."
            )
        emissao = data_referencia or date.today()
        vencimento = self._calcular_vencimento(emissao)
        if vencimento < emissao:
            raise BoletoInvalidoError(
                "A data de vencimento do boleto não pode ser anterior à data de emissão."
            )
        if _arredondar_moeda(valor_original) > Decimal("99999999.99"):
            raise BoletoInvalidoError(
                "Valor excede o limite máximo suportado para emissão de boleto."
            )

    def processar(
        self,
        pedido: "Pedido",
        data_referencia: Optional[date] = None,
    ) -> Pagamento:
        self.validar(pedido.valor_total, data_referencia=data_referencia)
        emissao = data_referencia or date.today()
        vencimento = self._calcular_vencimento(emissao)
        valor_final = _arredondar_moeda(pedido.valor_total)
        codigo_barras, linha_digitavel = self._gerar_codigos(
            pedido.id, valor_final, vencimento
        )

        return Pagamento(
            id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            metodo=self.tipo,
            valor_original=valor_final,
            desconto=Decimal("0.00"),
            acrescimo_juros=Decimal("0.00"),
            valor_final=valor_final,
            status=StatusPagamento.PENDENTE,
            criado_em=_agora_utc(),
            data_vencimento=vencimento,
            detalhes={
                "codigo_banco": self.codigo_banco,
                "codigo_barras": codigo_barras,
                "linha_digitavel": linha_digitavel,
                "data_emissao": emissao.isoformat(),
                "data_vencimento": vencimento.isoformat(),
            },
            _metodo_instancia=self,
        )

    def confirmar_compensacao(
        self,
        pagamento: Pagamento,
        data_pagamento: Optional[date] = None,
    ) -> str:
        if pagamento.metodo != TipoMetodoPagamento.BOLETO:
            raise CompensacaoPagamentoError(
                "A confirmação de compensação aplica-se apenas a pagamentos via boleto."
            )
        if pagamento.status == StatusPagamento.EXPIRADO:
            raise BoletoVencidoError(
                f"Boleto vencido em {pagamento.data_vencimento}. Liquidação recusada."
            )
        if pagamento.status != StatusPagamento.PENDENTE:
            raise CompensacaoPagamentoError(
                f"Boleto não está pendente para compensação (status atual: {pagamento.status.value})."
            )

        data_liq = data_pagamento or date.today()
        if (
            pagamento.data_vencimento is not None
            and data_liq > pagamento.data_vencimento
        ):
            pagamento.status = StatusPagamento.EXPIRADO
            raise BoletoVencidoError(
                f"Boleto vencido em {pagamento.data_vencimento.isoformat()} "
                f"(tentativa de liquidação em {data_liq.isoformat()})."
            )

        codigo_transacao = f"BOL-{uuid.uuid4().hex[:14].upper()}"
        pagamento.status = StatusPagamento.APROVADO
        pagamento.codigo_transacao = codigo_transacao
        pagamento.data_confirmacao = _agora_utc()
        pagamento.detalhes["data_compensacao"] = data_liq.isoformat()
        return codigo_transacao

    def estornar(self, pagamento: Pagamento, motivo: str) -> ResultadoEstorno:
        if pagamento.status != StatusPagamento.APROVADO:
            raise EstornoError(
                "Somente boletos compensados podem ser reembolsados/estornados."
            )
        return ResultadoEstorno(
            codigo_estorno=f"EST-BOL-{uuid.uuid4().hex[:10].upper()}",
            valor_estornado=pagamento.valor_final,
            data_estorno=_agora_utc(),
            motivo=motivo,
            observacao=(
                "Reembolso do boleto liquidado programado via transferência em conta."
            ),
        )


# =============================================================================
# Agregado Pedido e Processador de Pedidos e Pagamentos
# =============================================================================


class Pedido:
    """Entidade principal de pedido com proteção da máquina de estados."""

    _PADRAO_RASTREAMENTO = re.compile(r"^[A-Za-z0-9_-]{5,40}$")

    def __init__(
        self,
        cliente: Cliente,
        itens: Iterable[ItemPedido],
        pedido_id: Optional[str] = None,
        observacao_inicial: str = "Pedido criado",
    ) -> None:
        if not isinstance(cliente, Cliente):
            raise PedidoInvalidoError("Cliente deve ser uma instância válida de Cliente.")

        lista_itens = tuple(itens)
        if not lista_itens:
            raise PedidoInvalidoError(
                "O pedido deve possuir ao menos um item."
            )
        for item in lista_itens:
            if not isinstance(item, ItemPedido):
                raise PedidoInvalidoError(
                    "Todos os itens do pedido devem ser instâncias de ItemPedido."
                )

        if pedido_id is not None:
            if not isinstance(pedido_id, str) or not pedido_id.strip():
                raise PedidoInvalidoError("Identificador do pedido inválido.")
            id_final = pedido_id.strip()
        else:
            id_final = f"PED-{uuid.uuid4().hex[:10].upper()}"

        self._id = id_final
        self._cliente = cliente
        self._itens: Tuple[ItemPedido, ...] = lista_itens
        self._valor_total: Decimal = _arredondar_moeda(
            sum((item.subtotal for item in lista_itens), Decimal("0.00"))
        )
        self._estado: EstadoPedido = EstadoPedido.CRIADO
        self._criado_em: datetime = _agora_utc()
        self._historico: List[TransicaoEstado] = [
            TransicaoEstado(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                data_hora=self._criado_em,
                observacao=observacao_inicial,
            )
        ]
        self._pagamentos: List[Pagamento] = []
        self._envio: Optional[DadosEnvio] = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def cliente(self) -> Cliente:
        return self._cliente

    @property
    def itens(self) -> Tuple[ItemPedido, ...]:
        return self._itens

    @property
    def valor_total(self) -> Decimal:
        return self._valor_total

    @property
    def estado(self) -> EstadoPedido:
        return self._estado

    @property
    def criado_em(self) -> datetime:
        return self._criado_em

    @property
    def historico_transicoes(self) -> Tuple[TransicaoEstado, ...]:
        return tuple(self._historico)

    @property
    def pagamento(self) -> Optional[Pagamento]:
        return self._pagamentos[-1] if self._pagamentos else None

    @property
    def pagamentos(self) -> Tuple[Pagamento, ...]:
        return tuple(self._pagamentos)

    @property
    def envio(self) -> Optional[DadosEnvio]:
        return self._envio

    def pode_transicionar_para(self, destino: EstadoPedido) -> bool:
        return MaquinaEstadoPedido.pode_transicionar(self._estado, destino)

    def transicionar(
        self,
        novo_estado: EstadoPedido,
        observacao: str,
        data_hora: Optional[datetime] = None,
    ) -> TransicaoEstado:
        MaquinaEstadoPedido.validar_transicao(self._estado, novo_estado)
        estado_anterior = self._estado
        self._estado = novo_estado
        registro = TransicaoEstado(
            estado_anterior=estado_anterior,
            novo_estado=novo_estado,
            data_hora=data_hora or _agora_utc(),
            observacao=observacao.strip() if observacao else "",
        )
        self._historico.append(registro)
        return registro

    def registrar_pagamento(self, pagamento: Pagamento) -> None:
        if self._estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(self._estado, EstadoPedido.PAGO)
        self._pagamentos.append(pagamento)

    def despachar(
        self,
        codigo_rastreamento: str,
        transportadora: Optional[str] = None,
        observacao: Optional[str] = None,
    ) -> DadosEnvio:
        MaquinaEstadoPedido.validar_transicao(self._estado, EstadoPedido.ENVIADO)

        if not isinstance(codigo_rastreamento, str) or not codigo_rastreamento.strip():
            raise PedidoInvalidoError("Código de rastreamento é obrigatório para envio.")
        codigo_limpo = codigo_rastreamento.strip()
        if not self._PADRAO_RASTREAMENTO.fullmatch(codigo_limpo):
            raise PedidoInvalidoError(
                "Código de rastreamento inválido. Use de 5 a 40 caracteres alfanuméricos, '-' ou '_'."
            )

        transp_limpa = (
            transportadora.strip()
            if isinstance(transportadora, str) and transportadora.strip()
            else None
        )
        agora = _agora_utc()
        dados_envio = DadosEnvio(
            codigo_rastreamento=codigo_limpo,
            data_despacho=agora,
            transportadora=transp_limpa,
        )
        self._envio = dados_envio
        obs_padrao = f"Pedido despachado (rastreamento: {codigo_limpo})"
        if transp_limpa:
            obs_padrao += f" via {transp_limpa}"
        self.transicionar(
            EstadoPedido.ENVIADO,
            observacao=observacao or obs_padrao,
            data_hora=agora,
        )
        return dados_envio

    def resumo(self) -> Dict[str, Any]:
        return {
            "identificador": self._id,
            "criado_em": self._criado_em.isoformat(),
            "cliente": self._cliente.para_dict(),
            "estado_atual": self._estado.value,
            "itens": [item.para_dict() for item in self._itens],
            "valor_total": self._valor_total,
            "pagamento": self.pagamento.para_dict() if self.pagamento else None,
            "envio": self._envio.para_dict() if self._envio else None,
            "historico_transicoes": [t.para_dict() for t in self._historico],
        }

    def resumo_formatado(self) -> str:
        dados = self.resumo()
        linhas = [
            f"=== RESUMO DO PEDIDO {dados['identificador']} ===",
            f"Estado Atual : {dados['estado_atual']}",
            f"Cliente      : {dados['cliente']['nome']} ({dados['cliente']['id']})",
            "Itens:",
        ]
        for item in dados["itens"]:
            linhas.append(
                f"  - {item['produto']} | {item['quantidade']}x R$ {item['preco_unitario']} = R$ {item['subtotal']}"
            )
        linhas.append(f"Valor Total  : R$ {dados['valor_total']}")

        pag = dados["pagamento"]
        if pag:
            linhas.append(
                f"Pagamento    : {pag['metodo']} | Status: {pag['status']} | "
                f"Final: R$ {pag['valor_final']} (Desc: R$ {pag['desconto']}, Juros: R$ {pag['acrescimo_juros']})"
            )
            if pag["codigo_transacao"]:
                linhas.append(f"  Transação  : {pag['codigo_transacao']}")
            if pag["data_vencimento"]:
                linhas.append(f"  Vencimento : {pag['data_vencimento']}")
            if "linha_digitavel" in pag["detalhes"]:
                linhas.append(f"  Linha Dig. : {pag['detalhes']['linha_digitavel']}")
            if pag["estorno"]:
                est = pag["estorno"]
                linhas.append(
                    f"  Estorno    : {est['codigo_estorno']} | R$ {est['valor_estornado']} | {est['observacao']}"
                )
        else:
            linhas.append("Pagamento    : Nenhum pagamento registrado")

        if dados["envio"]:
            env = dados["envio"]
            linhas.append(
                f"Envio        : Rastreio {env['codigo_rastreamento']} "
                f"(Transportadora: {env['transportadora'] or 'N/A'})"
            )

        linhas.append("Histórico de Transições:")
        for tr in dados["historico_transicoes"]:
            origem = tr["estado_anterior"] or "INICIO"
            linhas.append(
                f"  [{tr['data_hora']}] {origem} -> {tr['novo_estado']} | {tr['observacao']}"
            )
        return "\n".join(linhas)


class ProcessadorPedidos:
    """Orquestrador responsável por gerenciar pedidos, pagamentos, envios e cancelamentos."""

    def __init__(self) -> None:
        self._pedidos: Dict[str, Pedido] = {}

    def criar_pedido(
        self,
        cliente: Cliente,
        itens: Iterable[ItemPedido],
        pedido_id: Optional[str] = None,
        observacao: str = "Pedido criado",
    ) -> Pedido:
        pedido = Pedido(
            cliente=cliente,
            itens=itens,
            pedido_id=pedido_id,
            observacao_inicial=observacao,
        )
        if pedido.id in self._pedidos:
            raise PedidoInvalidoError(
                f"Já existe um pedido cadastrado com o identificador '{pedido.id}'."
            )
        self._pedidos[pedido.id] = pedido
        return pedido

    def obter_pedido(self, pedido_id: str) -> Pedido:
        pedido = self._pedidos.get(pedido_id)
        if pedido is None:
            raise PedidoNaoEncontradoError(
                f"Pedido '{pedido_id}' não encontrado."
            )
        return pedido

    def listar_pedidos(
        self,
        estado: Optional[EstadoPedido] = None,
    ) -> List[Pedido]:
        pedidos = list(self._pedidos.values())
        if estado is not None:
            return [p for p in pedidos if p.estado == estado]
        return pedidos

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo_pagamento: MetodoPagamento,
        data_referencia: Optional[date] = None,
    ) -> Pagamento:
        if not isinstance(metodo_pagamento, MetodoPagamento):
            raise PagamentoError("Método de pagamento inválido.")

        pedido = self.obter_pedido(pedido_id)
        MaquinaEstadoPedido.validar_transicao(pedido.estado, EstadoPedido.PAGO)

        referencia = data_referencia or date.today()
        pagamento_atual = pedido.pagamento
        if (
            pagamento_atual is not None
            and pagamento_atual.status == StatusPagamento.PENDENTE
        ):
            if (
                pagamento_atual.data_vencimento is not None
                and referencia > pagamento_atual.data_vencimento
            ):
                pagamento_atual.status = StatusPagamento.EXPIRADO
            else:
                raise OperacaoPedidoInvalidaError(
                    "Já existe um pagamento pendente aguardando compensação para este pedido."
                )

        pagamento = metodo_pagamento.processar(pedido, data_referencia=referencia)
        pedido.registrar_pagamento(pagamento)

        if pagamento.status == StatusPagamento.APROVADO:
            pedido.transicionar(
                EstadoPedido.PAGO,
                observacao=(
                    f"Pagamento aprovado via {pagamento.metodo.value} "
                    f"(transação: {pagamento.codigo_transacao}, "
                    f"valor final: R$ {pagamento.valor_final})."
                ),
            )
        return pagamento

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        data_pagamento: Optional[date] = None,
    ) -> Pagamento:
        pedido = self.obter_pedido(pedido_id)
        pagamento = pedido.pagamento

        if pagamento is None or pagamento.metodo != TipoMetodoPagamento.BOLETO:
            raise CompensacaoPagamentoError(
                f"O pedido '{pedido.id}' não possui boleto registrado para compensação."
            )

        MaquinaEstadoPedido.validar_transicao(pedido.estado, EstadoPedido.PAGO)

        metodo_instancia = pagamento.metodo_instancia
        if not isinstance(metodo_instancia, PagamentoBoleto):
            raise CompensacaoPagamentoError(
                "Instância do método de pagamento boleto indisponível."
            )

        codigo_transacao = metodo_instancia.confirmar_compensacao(
            pagamento, data_pagamento=data_pagamento
        )
        pedido.transicionar(
            EstadoPedido.PAGO,
            observacao=(
                f"Boleto compensado com sucesso "
                f"(transação: {codigo_transacao}, valor: R$ {pagamento.valor_final})."
            ),
        )
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        transportadora: Optional[str] = None,
        observacao: Optional[str] = None,
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        pedido.despachar(
            codigo_rastreamento=codigo_rastreamento,
            transportadora=transportadora,
            observacao=observacao,
        )
        return pedido

    def cancelar_pedido(
        self,
        pedido_id: str,
        motivo: str = "Cancelamento solicitado pelo cliente",
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        MaquinaEstadoPedido.validar_transicao(pedido.estado, EstadoPedido.CANCELADO)

        motivo_limpo = (
            motivo.strip()
            if isinstance(motivo, str) and motivo.strip()
            else "Cancelamento solicitado"
        )
        estado_anterior = pedido.estado
        pagamento = pedido.pagamento
        observacao = f"Pedido cancelado. Motivo: {motivo_limpo}"

        if estado_anterior == EstadoPedido.PAGO and pagamento is not None:
            if pagamento.status == StatusPagamento.APROVADO:
                if pagamento.metodo_instancia is None:
                    raise EstornoError(
                        "Não foi possível localizar o processador do pagamento para estorno."
                    )
                resultado_estorno = pagamento.metodo_instancia.estornar(
                    pagamento, motivo_limpo
                )
                pagamento.estorno = resultado_estorno
                pagamento.status = StatusPagamento.ESTORNADO
                observacao = (
                    f"Pedido pago cancelado com estorno ({resultado_estorno.codigo_estorno} - "
                    f"R$ {resultado_estorno.valor_estornado}). Motivo: {motivo_limpo}"
                )
        elif pagamento is not None and pagamento.status == StatusPagamento.PENDENTE:
            pagamento.status = StatusPagamento.CANCELADO
            observacao = (
                f"Pedido cancelado e pagamento pendente invalidado. Motivo: {motivo_limpo}"
            )

        pedido.transicionar(EstadoPedido.CANCELADO, observacao=observacao)
        return pedido

    def consultar_resumo(self, pedido_id: str) -> Dict[str, Any]:
        return self.obter_pedido(pedido_id).resumo()


# =============================================================================
# Demonstração de Uso
# =============================================================================

if __name__ == "__main__":
    processador = ProcessadorPedidos()
    validade_futura = f"12/{(date.today().year + 2) % 100:02d}"

    cliente_ana = Cliente(
        nome="Ana Paula Souza",
        email="ana.souza@exemplo.com.br",
        documento="52998224725",
    )
    cliente_bruno = Cliente(
        nome="Bruno Oliveira",
        email="bruno.oliveira@exemplo.com.br",
    )

    # 1. Pedido pago com Cartão de Crédito parcelado com juros (5x > 3x sem juros)
    pedido_cartao = processador.criar_pedido(
        cliente=cliente_ana,
        itens=[
            ItemPedido("Notebook Ultrafino", 1, Decimal("3500.00")),
            ItemPedido("Mouse Sem Fio", 2, Decimal("120.00")),
        ],
    )
    cartao_valido = DadosCartao(
        numero="4532 0151 1283 0366",
        nome_titular="ANA P SOUZA",
        validade=validade_futura,
        cvv="482",
    )
    processador.processar_pagamento(
        pedido_cartao.id,
        PagamentoCartaoCredito(cartao_valido, parcelas=5),
    )
    processador.despachar_pedido(
        pedido_cartao.id,
        codigo_rastreamento="BR987654321BR",
        transportadora="Transportadora Express",
    )
    print(pedido_cartao.resumo_formatado(), "\n")

    # Tentativa inválida: cancelar pedido já enviado
    try:
        processador.cancelar_pedido(pedido_cartao.id, "Desistência tardia")
    except TransicaoEstadoInvalidaError as erro:
        print(f"[Bloqueio esperado] {erro}\n")

    # 2. Pedido pago via Pix com desconto à vista e posterior cancelamento com estorno
    pedido_pix = processador.criar_pedido(
        cliente=cliente_bruno,
        itens=[ItemPedido("Monitor 27\"", 1, Decimal("1200.00"))],
    )
    processador.processar_pagamento(
        pedido_pix.id,
        PagamentoPix(chave_pix="529.982.247-25", percentual_desconto=Decimal("0.05")),
    )
    processador.cancelar_pedido(pedido_pix.id, "Cliente optou por outro modelo")
    print(pedido_pix.resumo_formatado(), "\n")

    # 3. Pedido via Boleto (pendente -> bloqueia envio -> compensa -> envia)
    pedido_boleto = processador.criar_pedido(
        cliente=cliente_ana,
        itens=[ItemPedido("Teclado Mecânico", 1, Decimal("450.00"))],
    )
    pag_boleto = processador.processar_pagamento(
        pedido_boleto.id,
        PagamentoBoleto(dias_vencimento=3),
    )
    print(
        f"Boleto gerado: status={pag_boleto.status.value}, "
        f"estado_pedido={pedido_boleto.estado.value}, "
        f"linha_digitavel={pag_boleto.detalhes['linha_digitavel']}"
    )

    try:
        processador.despachar_pedido(pedido_boleto.id, "BR111222333BR")
    except TransicaoEstadoInvalidaError as erro:
        print(f"[Bloqueio esperado] {erro}")

    processador.confirmar_compensacao_boleto(pedido_boleto.id)
    processador.despachar_pedido(pedido_boleto.id, "BR111222333BR", "Correios")
    print(pedido_boleto.resumo_formatado(), "\n")

    # 4. Tentativa de liquidação de boleto vencido
    pedido_vencido = processador.criar_pedido(
        cliente=cliente_bruno,
        itens=[ItemPedido("Headset Gamer", 1, Decimal("300.00"))],
    )
    boleto_emitido = processador.processar_pagamento(
        pedido_vencido.id,
        PagamentoBoleto(dias_vencimento=2),
    )
    assert boleto_emitido.data_vencimento is not None
    try:
        processador.confirmar_compensacao_boleto(
            pedido_vencido.id,
            data_pagamento=boleto_emitido.data_vencimento + timedelta(days=1),
        )
    except BoletoVencidoError as erro:
        print(f"[Bloqueio esperado] {erro}")
