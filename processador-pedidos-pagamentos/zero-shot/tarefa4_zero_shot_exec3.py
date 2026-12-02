from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import re
from typing import Any, Callable, Optional, Sequence
import uuid

CENTAVO = Decimal("0.01")


# =============================================================================
# Exceções de Domínio
# =============================================================================


class ErroProcessadorPedidos(Exception):
    """Exceção base para todos os erros do sistema de pedidos e pagamentos."""


class ErroValidacao(ErroProcessadorPedidos):
    """Lançada quando dados estruturais de entrada são inválidos."""


class PedidoNaoEncontradoError(ErroProcessadorPedidos):
    """Lançada quando o pedido consultado não existe no processador."""

    def __init__(self, pedido_id: str) -> None:
        self.pedido_id = pedido_id
        super().__init__(f"Pedido '{pedido_id}' não encontrado.")


class TransicaoEstadoInvalidaError(ErroProcessadorPedidos):
    """Lançada quando uma transição de estado viola a máquina de estados do pedido."""

    def __init__(
        self,
        pedido_id: str,
        estado_atual: EstadoPedido,
        estado_destino: EstadoPedido,
    ) -> None:
        self.pedido_id = pedido_id
        self.estado_atual = estado_atual
        self.estado_destino = estado_destino
        super().__init__(
            f"Transição inválida para o pedido '{pedido_id}': "
            f"{estado_atual.value} -> {estado_destino.value}."
        )


class ErroPagamento(ErroProcessadorPedidos):
    """Exceção base para falhas relacionadas a pagamentos."""


class DadosPagamentoInvalidosError(ErroPagamento):
    """Lançada quando os dados ou condições do método de pagamento são inválidos."""


class BoletoVencidoError(ErroPagamento):
    """Lançada ao tentar liquidar um boleto após a data de vencimento."""

    def __init__(self, data_vencimento: date, data_liquidacao: date) -> None:
        self.data_vencimento = data_vencimento
        self.data_liquidacao = data_liquidacao
        super().__init__(
            f"Boleto vencido em {data_vencimento.isoformat()}; "
            f"tentativa de compensação em {data_liquidacao.isoformat()}."
        )


class EstadoPagamentoInvalidoError(ErroPagamento):
    """Lançada quando uma operação não é compatível com o status atual do pagamento."""


# =============================================================================
# Enumerações
# =============================================================================


class EstadoPedido(str, Enum):
    """Estados permitidos pela máquina de estados estrita do pedido."""

    CRIADO = "CRIADO"
    PAGO = "PAGO"
    ENVIADO = "ENVIADO"
    CANCELADO = "CANCELADO"


class TipoMetodoPagamento(str, Enum):
    """Métodos de pagamento suportados pelo processador."""

    CARTAO_CREDITO = "CARTAO_CREDITO"
    PIX = "PIX"
    BOLETO = "BOLETO"


class StatusPagamento(str, Enum):
    """Ciclo de vida de um pagamento vinculado a um pedido."""

    PENDENTE = "PENDENTE"
    CONFIRMADO = "CONFIRMADO"
    VENCIDO = "VENCIDO"
    CANCELADO = "CANCELADO"
    ESTORNADO = "ESTORNADO"


class TipoChavePix(str, Enum):
    """Formatos de chave Pix reconhecidos."""

    CPF = "CPF"
    EMAIL = "EMAIL"
    TELEFONE = "TELEFONE"
    ALEATORIA = "ALEATORIA"


# =============================================================================
# Utilitários de Validação e Cálculo
# =============================================================================


def _normalizar_decimal(
    valor: Decimal | int | float | str,
    campo: str,
    erro_cls: type[ErroProcessadorPedidos] = ErroValidacao,
) -> Decimal:
    if isinstance(valor, bool):
        raise erro_cls(f"O campo '{campo}' não pode ser booleano.")
    try:
        if isinstance(valor, float):
            numero = Decimal(str(valor))
        elif isinstance(valor, (Decimal, int, str)):
            numero = Decimal(valor)
        else:
            raise TypeError(type(valor).__name__)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise erro_cls(f"Valor numérico inválido para '{campo}': {valor!r}.") from exc

    if not numero.is_finite():
        raise erro_cls(f"O campo '{campo}' deve ser um número finito.")
    return numero


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _validar_texto_nao_vazio(
    valor: Any,
    campo: str,
    erro_cls: type[ErroProcessadorPedidos] = ErroValidacao,
) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise erro_cls(f"O campo '{campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro(
    valor: Any,
    campo: str,
    erro_cls: type[ErroProcessadorPedidos] = ErroValidacao,
) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise erro_cls(f"O campo '{campo}' deve ser um número inteiro.")
    return valor


def _luhn_valido(digitos: str) -> bool:
    soma = 0
    dobrar = False
    for caractere in reversed(digitos):
        valor = int(caractere)
        if dobrar:
            valor *= 2
            if valor > 9:
                valor -= 9
        soma += valor
        dobrar = not dobrar
    return soma % 10 == 0


def _validar_cpf(cpf: str) -> str:
    if not isinstance(cpf, str):
        raise DadosPagamentoInvalidosError("Chave Pix CPF deve ser uma string.")
    bruto = cpf.strip()
    if not re.fullmatch(r"(?:\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})", bruto):
        raise DadosPagamentoInvalidosError("Formato de CPF inválido.")
    digitos = re.sub(r"\D", "", bruto)
    if len(set(digitos)) == 1:
        raise DadosPagamentoInvalidosError("CPF inválido: dígitos repetidos.")

    soma1 = sum(int(digitos[i]) * (10 - i) for i in range(9))
    resto1 = soma1 % 11
    dv1 = 0 if resto1 < 2 else 11 - resto1

    soma2 = sum(int(digitos[i]) * (11 - i) for i in range(10))
    resto2 = soma2 % 11
    dv2 = 0 if resto2 < 2 else 11 - resto2

    if int(digitos[9]) != dv1 or int(digitos[10]) != dv2:
        raise DadosPagamentoInvalidosError("CPF inválido: dígitos verificadores incorretos.")
    return digitos


_EMAIL_REGEX = re.compile(
    r"^[a-zA-Z0-9](?:[a-zA-Z0-9._%+-]*[a-zA-Z0-9])?"
    r"@[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?"
    r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]*[a-zA-Z0-9])?)*\.[a-zA-Z]{2,}$"
)


def _validar_email(
    email: str,
    max_len: int = 254,
    erro_cls: type[ErroProcessadorPedidos] = ErroValidacao,
) -> str:
    if not isinstance(email, str):
        raise erro_cls("E-mail deve ser uma string.")
    limpo = email.strip().lower()
    if not limpo or len(limpo) > max_len or ".." in limpo.split("@")[0]:
        raise erro_cls(f"Formato de e-mail inválido: '{email}'.")
    if not _EMAIL_REGEX.fullmatch(limpo):
        raise erro_cls(f"Formato de e-mail inválido: '{email}'.")
    return limpo


def _modulo_10(numero: str) -> int:
    soma = 0
    fator = 2
    for ch in reversed(numero):
        produto = int(ch) * fator
        if produto >= 10:
            produto = (produto // 10) + (produto % 10)
        soma += produto
        fator = 1 if fator == 2 else 2
    resto = soma % 10
    return 0 if resto == 0 else 10 - resto


def _modulo_11_febraban(numero_43_digitos: str) -> int:
    soma = 0
    peso = 2
    for ch in reversed(numero_43_digitos):
        soma += int(ch) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - (soma % 11)
    if dv in (0, 10, 11):
        return 1
    return dv


# =============================================================================
# Máquina de Estados do Pedido
# =============================================================================


class MaquinaEstadosPedido:
    """Define e impõe as transições estritas permitidas para um pedido."""

    TRANSICOES_VALIDAS: dict[EstadoPedido, frozenset[EstadoPedido]] = {
        EstadoPedido.CRIADO: frozenset({EstadoPedido.PAGO, EstadoPedido.CANCELADO}),
        EstadoPedido.PAGO: frozenset({EstadoPedido.ENVIADO, EstadoPedido.CANCELADO}),
        EstadoPedido.ENVIADO: frozenset(),
        EstadoPedido.CANCELADO: frozenset(),
    }

    @classmethod
    def pode_transicionar(
        cls,
        estado_atual: EstadoPedido,
        novo_estado: EstadoPedido,
    ) -> bool:
        return novo_estado in cls.TRANSICOES_VALIDAS.get(estado_atual, frozenset())

    @classmethod
    def validar_transicao(
        cls,
        pedido_id: str,
        estado_atual: EstadoPedido,
        novo_estado: EstadoPedido,
    ) -> None:
        if not cls.pode_transicionar(estado_atual, novo_estado):
            raise TransicaoEstadoInvalidaError(pedido_id, estado_atual, novo_estado)


# =============================================================================
# Modelos de Domínio e Configurações
# =============================================================================


@dataclass(frozen=True)
class Cliente:
    """Representa o cliente titular de um pedido."""

    nome: str
    email: str
    documento: str = ""
    id: str = field(default_factory=lambda: str(uuid.uuid4()))

    def __post_init__(self) -> None:
        object.__setattr__(self, "nome", _validar_texto_nao_vazio(self.nome, "nome"))
        object.__setattr__(self, "email", _validar_email(self.email, erro_cls=ErroValidacao))
        object.__setattr__(self, "id", _validar_texto_nao_vazio(self.id, "id"))
        if not isinstance(self.documento, str):
            raise ErroValidacao("O campo 'documento' deve ser uma string.")
        object.__setattr__(self, "documento", self.documento.strip())


@dataclass(frozen=True)
class ItemPedido:
    """Item individual que compõe um pedido."""

    produto: str
    quantidade: int
    preco_unitario: Decimal

    def __post_init__(self) -> None:
        produto_limpo = _validar_texto_nao_vazio(self.produto, "produto")
        qtd = _validar_inteiro(self.quantidade, "quantidade")
        if qtd <= 0:
            raise ErroValidacao("A quantidade do item deve ser maior que zero.")

        preco = _arredondar_moeda(_normalizar_decimal(self.preco_unitario, "preco_unitario"))
        if preco <= Decimal("0.00"):
            raise ErroValidacao("O preço unitário deve ser maior que zero.")

        object.__setattr__(self, "produto", produto_limpo)
        object.__setattr__(self, "quantidade", qtd)
        object.__setattr__(self, "preco_unitario", preco)

    @property
    def subtotal(self) -> Decimal:
        return _arredondar_moeda(self.preco_unitario * self.quantidade)


@dataclass(frozen=True)
class TransicaoEstado:
    """Registro imutável no histórico de transições de estado do pedido."""

    estado_anterior: Optional[EstadoPedido]
    novo_estado: EstadoPedido
    data_hora: datetime
    observacao: str


@dataclass(frozen=True)
class RegistroEstorno:
    """Comprovante de estorno financeiro realizado ao cancelar pedido pago."""

    codigo_estorno: str
    valor_estornado: Decimal
    data_estorno: datetime
    motivo: str
    metodo_estorno: str


@dataclass(frozen=True)
class PoliticaCartaoCredito:
    """Regras comerciais aplicáveis ao pagamento via cartão de crédito."""

    max_parcelas: int = 12
    parcelas_sem_juros: int = 3
    taxa_juros_mensal: Decimal = Decimal("0.02")
    valor_minimo_parcela: Decimal = Decimal("10.00")

    def __post_init__(self) -> None:
        max_p = _validar_inteiro(self.max_parcelas, "max_parcelas", DadosPagamentoInvalidosError)
        sem_juros = _validar_inteiro(
            self.parcelas_sem_juros, "parcelas_sem_juros", DadosPagamentoInvalidosError
        )
        if max_p < 1:
            raise DadosPagamentoInvalidosError("max_parcelas deve ser ao menos 1.")
        if sem_juros < 1:
            raise DadosPagamentoInvalidosError("parcelas_sem_juros deve ser ao menos 1.")

        taxa = _normalizar_decimal(
            self.taxa_juros_mensal, "taxa_juros_mensal", DadosPagamentoInvalidosError
        )
        if taxa < Decimal("0.00"):
            raise DadosPagamentoInvalidosError("taxa_juros_mensal não pode ser negativa.")

        min_parcela = _arredondar_moeda(
            _normalizar_decimal(
                self.valor_minimo_parcela, "valor_minimo_parcela", DadosPagamentoInvalidosError
            )
        )
        if min_parcela <= Decimal("0.00"):
            raise DadosPagamentoInvalidosError("valor_minimo_parcela deve ser positivo.")

        object.__setattr__(self, "max_parcelas", max_p)
        object.__setattr__(self, "parcelas_sem_juros", sem_juros)
        object.__setattr__(self, "taxa_juros_mensal", taxa)
        object.__setattr__(self, "valor_minimo_parcela", min_parcela)


@dataclass(frozen=True)
class PoliticaPix:
    """Regras comerciais aplicáveis ao pagamento instantâneo via Pix."""

    percentual_desconto: Decimal = Decimal("0.05")

    def __post_init__(self) -> None:
        desconto = _normalizar_decimal(
            self.percentual_desconto, "percentual_desconto", DadosPagamentoInvalidosError
        )
        if not (Decimal("0.00") <= desconto < Decimal("1.00")):
            raise DadosPagamentoInvalidosError(
                "percentual_desconto deve estar entre 0 (inclusive) e 1 (exclusivo)."
            )
        object.__setattr__(self, "percentual_desconto", desconto)


@dataclass(frozen=True)
class PoliticaBoleto:
    """Regras de emissão aplicáveis ao pagamento por boleto bancário."""

    dias_vencimento_padrao: int = 3
    codigo_banco: str = "001"

    def __post_init__(self) -> None:
        dias = _validar_inteiro(
            self.dias_vencimento_padrao,
            "dias_vencimento_padrao",
            DadosPagamentoInvalidosError,
        )
        if dias < 0:
            raise DadosPagamentoInvalidosError("dias_vencimento_padrao não pode ser negativo.")
        if not isinstance(self.codigo_banco, str) or not re.fullmatch(r"\d{3}", self.codigo_banco):
            raise DadosPagamentoInvalidosError("codigo_banco deve conter exatamente 3 dígitos.")
        object.__setattr__(self, "dias_vencimento_padrao", dias)


@dataclass(frozen=True)
class ConfiguracaoPagamentos:
    """Agrupador de políticas por método de pagamento."""

    cartao: PoliticaCartaoCredito = field(default_factory=PoliticaCartaoCredito)
    pix: PoliticaPix = field(default_factory=PoliticaPix)
    boleto: PoliticaBoleto = field(default_factory=PoliticaBoleto)


# =============================================================================
# Entidade de Pagamento e Estratégias de Métodos de Pagamento
# =============================================================================


class Pagamento:
    """Representa um registro de pagamento e seu ciclo de vida associado a um pedido."""

    def __init__(
        self,
        *,
        pedido_id: str,
        tipo_metodo: TipoMetodoPagamento,
        status: StatusPagamento,
        valor_original: Decimal,
        valor_desconto: Decimal,
        valor_juros: Decimal,
        valor_final: Decimal,
        criado_em: datetime,
        metodo_estrategia: MetodoPagamento,
        confirmado_em: Optional[datetime] = None,
        codigo_transacao: Optional[str] = None,
        detalhes: Optional[dict[str, Any]] = None,
        pagamento_id: Optional[str] = None,
    ) -> None:
        self._id = pagamento_id or str(uuid.uuid4())
        self._pedido_id = pedido_id
        self._tipo_metodo = tipo_metodo
        self._status = status
        self._valor_original = _arredondar_moeda(valor_original)
        self._valor_desconto = _arredondar_moeda(valor_desconto)
        self._valor_juros = _arredondar_moeda(valor_juros)
        self._valor_final = _arredondar_moeda(valor_final)
        self._criado_em = criado_em
        self._confirmado_em = confirmado_em
        self._codigo_transacao = codigo_transacao
        self._detalhes: dict[str, Any] = dict(detalhes or {})
        self._metodo_estrategia = metodo_estrategia
        self._estorno: Optional[RegistroEstorno] = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def pedido_id(self) -> str:
        return self._pedido_id

    @property
    def tipo_metodo(self) -> TipoMetodoPagamento:
        return self._tipo_metodo

    @property
    def status(self) -> StatusPagamento:
        return self._status

    @property
    def valor_original(self) -> Decimal:
        return self._valor_original

    @property
    def valor_desconto(self) -> Decimal:
        return self._valor_desconto

    @property
    def valor_juros(self) -> Decimal:
        return self._valor_juros

    @property
    def valor_final(self) -> Decimal:
        return self._valor_final

    @property
    def criado_em(self) -> datetime:
        return self._criado_em

    @property
    def confirmado_em(self) -> Optional[datetime]:
        return self._confirmado_em

    @property
    def codigo_transacao(self) -> Optional[str]:
        return self._codigo_transacao

    @property
    def detalhes(self) -> dict[str, Any]:
        return dict(self._detalhes)

    @property
    def estorno(self) -> Optional[RegistroEstorno]:
        return self._estorno

    def confirmar_liquidacao(
        self,
        codigo_transacao: str,
        confirmado_em: datetime,
        data_compensacao: Optional[date] = None,
    ) -> None:
        if self._status != StatusPagamento.PENDENTE:
            raise EstadoPagamentoInvalidoError(
                f"Pagamento '{self._id}' não está pendente (status atual: {self._status.value})."
            )
        self._status = StatusPagamento.CONFIRMADO
        self._codigo_transacao = codigo_transacao
        self._confirmado_em = confirmado_em
        if data_compensacao is not None:
            self._detalhes["data_compensacao"] = data_compensacao

    def marcar_vencido(self, data_verificacao: date) -> None:
        if self._status != StatusPagamento.PENDENTE:
            raise EstadoPagamentoInvalidoError(
                f"Pagamento '{self._id}' não está pendente para ser marcado como vencido."
            )
        self._status = StatusPagamento.VENCIDO
        self._detalhes["data_vencimento_detectada_em"] = data_verificacao

    def marcar_cancelado(self, data_cancelamento: datetime, motivo: str) -> None:
        if self._status != StatusPagamento.PENDENTE:
            raise EstadoPagamentoInvalidoError(
                f"Apenas pagamentos pendentes podem ser cancelados diretamente "
                f"(status atual: {self._status.value})."
            )
        self._status = StatusPagamento.CANCELADO
        self._detalhes["cancelado_em"] = data_cancelamento
        self._detalhes["motivo_cancelamento"] = motivo

    def estornar(self, motivo: str, data_estorno: datetime) -> RegistroEstorno:
        if self._status != StatusPagamento.CONFIRMADO:
            raise EstadoPagamentoInvalidoError(
                f"Apenas pagamentos confirmados podem ser estornados "
                f"(status atual: {self._status.value})."
            )
        registro = self._metodo_estrategia.gerar_estorno(self, motivo, data_estorno)
        self._status = StatusPagamento.ESTORNADO
        self._estorno = registro
        return registro

    def para_dict(self) -> dict[str, Any]:
        detalhes_serializados: dict[str, Any] = {}
        for chave, valor in self._detalhes.items():
            if isinstance(valor, Decimal):
                detalhes_serializados[chave] = f"{valor:.2f}"
            elif isinstance(valor, (date, datetime)):
                detalhes_serializados[chave] = valor.isoformat()
            else:
                detalhes_serializados[chave] = valor

        dados: dict[str, Any] = {
            "id": self._id,
            "tipo_metodo": self._tipo_metodo.value,
            "status": self._status.value,
            "valor_original": f"{self._valor_original:.2f}",
            "valor_desconto": f"{self._valor_desconto:.2f}",
            "valor_juros": f"{self._valor_juros:.2f}",
            "valor_final": f"{self._valor_final:.2f}",
            "criado_em": self._criado_em.isoformat(),
            "confirmado_em": self._confirmado_em.isoformat() if self._confirmado_em else None,
            "codigo_transacao": self._codigo_transacao,
            "detalhes": detalhes_serializados,
            "estorno": None,
        }
        if self._estorno is not None:
            dados["estorno"] = {
                "codigo_estorno": self._estorno.codigo_estorno,
                "valor_estornado": f"{self._estorno.valor_estornado:.2f}",
                "data_estorno": self._estorno.data_estorno.isoformat(),
                "motivo": self._estorno.motivo,
                "metodo_estorno": self._estorno.metodo_estorno,
            }
        return dados


class MetodoPagamento(ABC):
    """Interface abstrata para implementação polimórfica de métodos de pagamento."""

    @property
    @abstractmethod
    def tipo(self) -> TipoMetodoPagamento:
        """Identificador do método de pagamento."""

    @abstractmethod
    def validar(
        self,
        valor_base: Decimal,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> None:
        """Valida os dados e regras comerciais do método de pagamento."""

    @abstractmethod
    def processar(
        self,
        pedido: Pedido,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> Pagamento:
        """Valida e executa o processamento do pagamento para o pedido informado."""

    @abstractmethod
    def gerar_estorno(
        self,
        pagamento: Pagamento,
        motivo: str,
        referencia: datetime,
    ) -> RegistroEstorno:
        """Executa a lógica específica de estorno do método de pagamento."""


class CartaoCredito(MetodoPagamento):
    """Pagamento por cartão de crédito com Luhn, validade, CVV, parcelas e juros."""

    def __init__(
        self,
        numero: str,
        titular: str,
        validade: str,
        cvv: str,
        parcelas: int = 1,
    ) -> None:
        self.numero = numero
        self.titular = titular
        self.validade = validade
        self.cvv = cvv
        self.parcelas = parcelas

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.CARTAO_CREDITO

    def _limpar_e_validar_numero(self) -> str:
        if not isinstance(self.numero, str):
            raise DadosPagamentoInvalidosError("Número do cartão deve ser uma string.")
        sem_separadores = self.numero.strip().replace(" ", "").replace("-", "")
        if not re.fullmatch(r"\d{13,19}", sem_separadores):
            raise DadosPagamentoInvalidosError(
                "Número do cartão deve conter entre 13 e 19 dígitos numéricos."
            )
        if len(set(sem_separadores)) == 1:
            raise DadosPagamentoInvalidosError("Número do cartão inválido.")
        if not _luhn_valido(sem_separadores):
            raise DadosPagamentoInvalidosError(
                "Número do cartão inválido (falha na verificação de Luhn)."
            )
        return sem_separadores

    def _validar_validade(self, referencia: datetime) -> tuple[int, int]:
        if not isinstance(self.validade, str):
            raise DadosPagamentoInvalidosError("Data de validade deve estar no formato MM/AA ou MM/AAAA.")
        texto = self.validade.strip()
        match = re.fullmatch(r"(\d{1,2})/(\d{2}|\d{4})", texto)
        if not match:
            raise DadosPagamentoInvalidosError(
                "Data de validade inválida. Utilize o formato MM/AA ou MM/AAAA."
            )
        mes = int(match.group(1))
        ano_str = match.group(2)
        if not (1 <= mes <= 12):
            raise DadosPagamentoInvalidosError(f"Mês de validade inválido: {mes:02d}.")
        ano = 2000 + int(ano_str) if len(ano_str) == 2 else int(ano_str)
        if (ano, mes) < (referencia.year, referencia.month):
            raise DadosPagamentoInvalidosError(
                f"Cartão de crédito expirado em {mes:02d}/{ano}."
            )
        return mes, ano

    def _validar_cvv(self) -> str:
        if not isinstance(self.cvv, str):
            raise DadosPagamentoInvalidosError("CVV deve ser uma string numérica.")
        cvv_limpo = self.cvv.strip()
        if not re.fullmatch(r"\d{3,4}", cvv_limpo):
            raise DadosPagamentoInvalidosError("CVV inválido: informe 3 ou 4 dígitos numéricos.")
        return cvv_limpo

    def _calcular_parcelamento(
        self,
        valor_base: Decimal,
        politica: PoliticaCartaoCredito,
    ) -> tuple[Decimal, Decimal, Decimal]:
        parcelas = _validar_inteiro(
            self.parcelas, "parcelas", DadosPagamentoInvalidosError
        )
        if parcelas < 1 or parcelas > politica.max_parcelas:
            raise DadosPagamentoInvalidosError(
                f"Número de parcelas ({parcelas}) fora do permitido (1 a {politica.max_parcelas})."
            )

        if parcelas <= politica.parcelas_sem_juros or politica.taxa_juros_mensal == Decimal("0.00"):
            valor_final = _arredondar_moeda(valor_base)
            valor_juros = Decimal("0.00")
        else:
            fator_juros = (Decimal("1.00") + politica.taxa_juros_mensal) ** parcelas
            valor_final = _arredondar_moeda(valor_base * fator_juros)
            valor_juros = valor_final - _arredondar_moeda(valor_base)

        valor_parcela = _arredondar_moeda(valor_final / Decimal(parcelas))
        if valor_parcela < politica.valor_minimo_parcela:
            raise DadosPagamentoInvalidosError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo permitido "
                f"(R$ {politica.valor_minimo_parcela:.2f})."
            )
        return valor_final, valor_juros, valor_parcela

    @staticmethod
    def _identificar_bandeira(digitos: str) -> str:
        if digitos.startswith("4"):
            return "Visa"
        if re.match(r"^(?:5[1-5]|2(?:22[1-9]|2[3-9]\d|[3-6]\d\d|7[01]\d|720))", digitos):
            return "Mastercard"
        if digitos.startswith(("34", "37")):
            return "American Express"
        if digitos.startswith(("6011", "65")) or re.match(r"^64[4-9]", digitos):
            return "Discover"
        return "Outra"

    def validar(
        self,
        valor_base: Decimal,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> None:
        _validar_texto_nao_vazio(self.titular, "titular", DadosPagamentoInvalidosError)
        self._limpar_e_validar_numero()
        self._validar_validade(referencia)
        self._validar_cvv()
        self._calcular_parcelamento(valor_base, configuracao.cartao)

    def processar(
        self,
        pedido: Pedido,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> Pagamento:
        titular = _validar_texto_nao_vazio(self.titular, "titular", DadosPagamentoInvalidosError)
        digitos = self._limpar_e_validar_numero()
        mes, ano = self._validar_validade(referencia)
        self._validar_cvv()
        valor_final, valor_juros, valor_parcela = self._calcular_parcelamento(
            pedido.valor_total, configuracao.cartao
        )

        cartao_mascarado = f"**** **** **** {digitos[-4:]}"
        bandeira = self._identificar_bandeira(digitos)
        codigo_autorizacao = f"CC-{uuid.uuid4().hex[:12].upper()}"

        return Pagamento(
            pedido_id=pedido.id,
            tipo_metodo=self.tipo,
            status=StatusPagamento.CONFIRMADO,
            valor_original=pedido.valor_total,
            valor_desconto=Decimal("0.00"),
            valor_juros=valor_juros,
            valor_final=valor_final,
            criado_em=referencia,
            confirmado_em=referencia,
            codigo_transacao=codigo_autorizacao,
            metodo_estrategia=self,
            detalhes={
                "titular": titular,
                "bandeira": bandeira,
                "cartao_mascarado": cartao_mascarado,
                "validade": f"{mes:02d}/{ano}",
                "parcelas": self.parcelas,
                "valor_parcela": valor_parcela,
                "com_juros": valor_juros > Decimal("0.00"),
                "taxa_juros_mensal": (
                    configuracao.cartao.taxa_juros_mensal
                    if valor_juros > Decimal("0.00")
                    else Decimal("0.00")
                ),
            },
        )

    def gerar_estorno(
        self,
        pagamento: Pagamento,
        motivo: str,
        referencia: datetime,
    ) -> RegistroEstorno:
        cartao = pagamento.detalhes.get("cartao_mascarado", "cartão")
        return RegistroEstorno(
            codigo_estorno=f"EST-CC-{uuid.uuid4().hex[:10].upper()}",
            valor_estornado=pagamento.valor_final,
            data_estorno=referencia,
            motivo=motivo,
            metodo_estorno=f"Estorno na fatura do cartão {cartao}",
        )


class Pix(MetodoPagamento):
    """Pagamento instantâneo via Pix com validação de chave e desconto à vista."""

    _TELEFONE_BR_FORMATADO_REGEX = re.compile(r"^\(\d{2}\)\s?\d{4,5}-?\d{4}$")
    _UUID_REGEX = re.compile(
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )

    def __init__(
        self,
        chave: str,
        tipo_chave: Optional[TipoChavePix] = None,
    ) -> None:
        self.chave = chave
        self.tipo_chave = tipo_chave

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.PIX

    @staticmethod
    def _validar_telefone(chave: str) -> str:
        bruto = chave.strip()
        if not re.fullmatch(r"\+?[\d\s()-]+", bruto):
            raise DadosPagamentoInvalidosError(f"Telefone Pix inválido: '{chave}'.")
        if "+" in bruto[1:]:
            raise DadosPagamentoInvalidosError(f"Telefone Pix inválido: '{chave}'.")

        compacto = re.sub(r"[\s()-]", "", bruto)
        if compacto.startswith("+"):
            if compacto.startswith("+55"):
                if not re.fullmatch(r"\+55[1-9]{2}(?:9\d{8}|[2-8]\d{7})", compacto):
                    raise DadosPagamentoInvalidosError(
                        f"Telefone brasileiro Pix inválido: '{chave}'."
                    )
            elif not re.fullmatch(r"\+[1-9]\d{7,14}", compacto):
                raise DadosPagamentoInvalidosError(
                    f"Telefone internacional Pix inválido (padrão E.164): '{chave}'."
                )
            return compacto

        if not re.fullmatch(r"[1-9]{2}(?:9\d{8}|[2-8]\d{7})", compacto):
            raise DadosPagamentoInvalidosError(f"Telefone Pix inválido: '{chave}'.")
        return f"+55{compacto}"

    @classmethod
    def _validar_chave_aleatoria(cls, chave: str) -> str:
        limpa = chave.strip().lower()
        if not cls._UUID_REGEX.fullmatch(limpa):
            raise DadosPagamentoInvalidosError(
                f"Chave aleatória Pix inválida (esperado UUID): '{chave}'."
            )
        return str(uuid.UUID(limpa))

    def _resolver_e_validar_chave(self) -> tuple[TipoChavePix, str]:
        bruta = _validar_texto_nao_vazio(self.chave, "chave", DadosPagamentoInvalidosError)

        if self.tipo_chave is not None:
            if not isinstance(self.tipo_chave, TipoChavePix):
                raise DadosPagamentoInvalidosError("Tipo de chave Pix inválido.")
            if self.tipo_chave == TipoChavePix.CPF:
                return TipoChavePix.CPF, _validar_cpf(bruta)
            if self.tipo_chave == TipoChavePix.EMAIL:
                return TipoChavePix.EMAIL, _validar_email(
                    bruta, max_len=77, erro_cls=DadosPagamentoInvalidosError
                )
            if self.tipo_chave == TipoChavePix.TELEFONE:
                return TipoChavePix.TELEFONE, self._validar_telefone(bruta)
            return TipoChavePix.ALEATORIA, self._validar_chave_aleatoria(bruta)

        if "@" in bruta:
            return TipoChavePix.EMAIL, _validar_email(
                bruta, max_len=77, erro_cls=DadosPagamentoInvalidosError
            )
        if bruta.startswith("+") or self._TELEFONE_BR_FORMATADO_REGEX.fullmatch(bruta):
            return TipoChavePix.TELEFONE, self._validar_telefone(bruta)
        if self._UUID_REGEX.fullmatch(bruta):
            return TipoChavePix.ALEATORIA, self._validar_chave_aleatoria(bruta)
        if re.fullmatch(r"(?:\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})", bruta):
            return TipoChavePix.CPF, _validar_cpf(bruta)

        raise DadosPagamentoInvalidosError(
            f"Chave Pix '{self.chave}' não corresponde a CPF, e-mail, telefone ou chave aleatória válidos."
        )

    def validar(
        self,
        valor_base: Decimal,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> None:
        self._resolver_e_validar_chave()

    def processar(
        self,
        pedido: Pedido,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> Pagamento:
        tipo_chave, chave_normalizada = self._resolver_e_validar_chave()
        percentual = configuracao.pix.percentual_desconto
        desconto = _arredondar_moeda(pedido.valor_total * percentual)
        valor_final = pedido.valor_total - desconto
        if valor_final <= Decimal("0.00"):
            valor_final = CENTAVO
            desconto = pedido.valor_total - valor_final

        codigo_transacao = f"PIX-{uuid.uuid4().hex[:16].upper()}"

        return Pagamento(
            pedido_id=pedido.id,
            tipo_metodo=self.tipo,
            status=StatusPagamento.CONFIRMADO,
            valor_original=pedido.valor_total,
            valor_desconto=desconto,
            valor_juros=Decimal("0.00"),
            valor_final=valor_final,
            criado_em=referencia,
            confirmado_em=referencia,
            codigo_transacao=codigo_transacao,
            metodo_estrategia=self,
            detalhes={
                "tipo_chave": tipo_chave.value,
                "chave_pix": chave_normalizada,
                "percentual_desconto": percentual,
            },
        )

    def gerar_estorno(
        self,
        pagamento: Pagamento,
        motivo: str,
        referencia: datetime,
    ) -> RegistroEstorno:
        return RegistroEstorno(
            codigo_estorno=f"EST-PIX-{uuid.uuid4().hex[:10].upper()}",
            valor_estornado=pagamento.valor_final,
            data_estorno=referencia,
            motivo=motivo,
            metodo_estorno="Devolução instantânea Pix (MED)",
        )


class Boleto(MetodoPagamento):
    """Pagamento por boleto bancário com compensação posterior e validação de vencimento."""

    _DATA_BASE_ANTIGA = date(1997, 10, 7)
    _DATA_BASE_ATUAL = date(2025, 2, 22)

    def __init__(
        self,
        dias_vencimento: Optional[int] = None,
        data_vencimento: Optional[date] = None,
    ) -> None:
        self.dias_vencimento = dias_vencimento
        self.data_vencimento = data_vencimento

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.BOLETO

    def _resolver_vencimento(
        self,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> date:
        data_emissao = referencia.date()
        if self.data_vencimento is not None and self.dias_vencimento is not None:
            raise DadosPagamentoInvalidosError(
                "Informe apenas 'dias_vencimento' ou 'data_vencimento', não ambos."
            )

        if self.data_vencimento is not None:
            if isinstance(self.data_vencimento, datetime):
                vencimento = self.data_vencimento.date()
            elif isinstance(self.data_vencimento, date):
                vencimento = self.data_vencimento
            else:
                raise DadosPagamentoInvalidosError("data_vencimento deve ser do tipo date.")
            if vencimento < data_emissao:
                raise DadosPagamentoInvalidosError(
                    "A data de vencimento do boleto não pode ser anterior à data de emissão."
                )
            return vencimento

        dias = (
            configuracao.boleto.dias_vencimento_padrao
            if self.dias_vencimento is None
            else _validar_inteiro(
                self.dias_vencimento, "dias_vencimento", DadosPagamentoInvalidosError
            )
        )
        if dias < 0:
            raise DadosPagamentoInvalidosError("dias_vencimento não pode ser negativo.")
        return data_emissao + timedelta(days=dias)

    @classmethod
    def _calcular_fator_vencimento(cls, vencimento: date) -> str:
        if vencimento >= cls._DATA_BASE_ATUAL:
            fator = ((vencimento - cls._DATA_BASE_ATUAL).days % 9000) + 1000
        elif vencimento >= cls._DATA_BASE_ANTIGA:
            fator = (vencimento - cls._DATA_BASE_ANTIGA).days
        else:
            fator = 0
        return f"{fator:04d}"

    @classmethod
    def _gerar_codigos_febraban(
        cls,
        codigo_banco: str,
        valor: Decimal,
        vencimento: date,
    ) -> tuple[str, str]:
        centavos = int((valor * 100).to_integral_value(rounding=ROUND_HALF_UP))
        if centavos <= 0 or centavos > 9_999_999_999:
            raise DadosPagamentoInvalidosError(
                "Valor do boleto fora do intervalo suportado pelo código de barras."
            )

        fator = cls._calcular_fator_vencimento(vencimento)
        valor_10 = f"{centavos:010d}"
        campo_livre = f"{uuid.uuid4().int % (10**25):025d}"
        bloco_43 = f"{codigo_banco}9{fator}{valor_10}{campo_livre}"
        dv_geral = _modulo_11_febraban(bloco_43)
        codigo_barras = f"{bloco_43[:4]}{dv_geral}{bloco_43[4:]}"

        c1_base = codigo_barras[0:4] + codigo_barras[19:24]
        c1 = f"{c1_base}{_modulo_10(c1_base)}"

        c2_base = codigo_barras[24:34]
        c2 = f"{c2_base}{_modulo_10(c2_base)}"

        c3_base = codigo_barras[34:44]
        c3 = f"{c3_base}{_modulo_10(c3_base)}"

        c4 = codigo_barras[4]
        c5 = codigo_barras[5:19]
        linha_digitavel = (
            f"{c1[:5]}.{c1[5:]} {c2[:5]}.{c2[5:]} {c3[:5]}.{c3[5:]} {c4} {c5}"
        )
        return codigo_barras, linha_digitavel

    def validar(
        self,
        valor_base: Decimal,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> None:
        self._resolver_vencimento(configuracao, referencia)
        centavos = int((_arredondar_moeda(valor_base) * 100).to_integral_value())
        if centavos <= 0 or centavos > 9_999_999_999:
            raise DadosPagamentoInvalidosError(
                "Valor do boleto fora do limite suportado para emissão."
            )

    def processar(
        self,
        pedido: Pedido,
        configuracao: ConfiguracaoPagamentos,
        referencia: datetime,
    ) -> Pagamento:
        vencimento = self._resolver_vencimento(configuracao, referencia)
        codigo_barras, linha_digitavel = self._gerar_codigos_febraban(
            configuracao.boleto.codigo_banco,
            pedido.valor_total,
            vencimento,
        )

        return Pagamento(
            pedido_id=pedido.id,
            tipo_metodo=self.tipo,
            status=StatusPagamento.PENDENTE,
            valor_original=pedido.valor_total,
            valor_desconto=Decimal("0.00"),
            valor_juros=Decimal("0.00"),
            valor_final=pedido.valor_total,
            criado_em=referencia,
            confirmado_em=None,
            codigo_transacao=None,
            metodo_estrategia=self,
            detalhes={
                "codigo_barras": codigo_barras,
                "linha_digitavel": linha_digitavel,
                "data_emissao": referencia.date(),
                "data_vencimento": vencimento,
            },
        )

    @staticmethod
    def confirmar_compensacao(
        pagamento: Pagamento,
        data_compensacao: Optional[date],
        referencia: datetime,
    ) -> Pagamento:
        if pagamento.tipo_metodo != TipoMetodoPagamento.BOLETO:
            raise EstadoPagamentoInvalidoError("O pagamento informado não é um boleto.")
        if pagamento.status != StatusPagamento.PENDENTE:
            raise EstadoPagamentoInvalidoError(
                f"Boleto não pode ser liquidado no status '{pagamento.status.value}'."
            )

        if data_compensacao is None:
            data_efetiva = referencia.date()
        elif isinstance(data_compensacao, datetime):
            data_efetiva = data_compensacao.date()
        elif isinstance(data_compensacao, date):
            data_efetiva = data_compensacao
        else:
            raise DadosPagamentoInvalidosError("data_compensacao deve ser do tipo date.")

        vencimento: date = pagamento.detalhes["data_vencimento"]
        if data_efetiva > vencimento:
            pagamento.marcar_vencido(data_efetiva)
            raise BoletoVencidoError(vencimento, data_efetiva)

        codigo_liquidacao = f"BOL-{uuid.uuid4().hex[:14].upper()}"
        pagamento.confirmar_liquidacao(
            codigo_transacao=codigo_liquidacao,
            confirmado_em=referencia,
            data_compensacao=data_efetiva,
        )
        return pagamento

    def gerar_estorno(
        self,
        pagamento: Pagamento,
        motivo: str,
        referencia: datetime,
    ) -> RegistroEstorno:
        return RegistroEstorno(
            codigo_estorno=f"EST-BOL-{uuid.uuid4().hex[:10].upper()}",
            valor_estornado=pagamento.valor_final,
            data_estorno=referencia,
            motivo=motivo,
            metodo_estorno="Reembolso via transferência/crédito em conta bancária",
        )


# =============================================================================
# Pedido e Resumo Completo
# =============================================================================


@dataclass(frozen=True)
class ResumoPedido:
    """Visão consolidada e imutável de um pedido com pagamentos e histórico de estados."""

    pedido_id: str
    cliente: Cliente
    itens: tuple[ItemPedido, ...]
    valor_total: Decimal
    estado_atual: EstadoPedido
    criado_em: datetime
    codigo_rastreamento: Optional[str]
    pagamentos: tuple[dict[str, Any], ...]
    historico_transicoes: tuple[TransicaoEstado, ...]

    def para_dict(self) -> dict[str, Any]:
        return {
            "pedido_id": self.pedido_id,
            "cliente": {
                "id": self.cliente.id,
                "nome": self.cliente.nome,
                "email": self.cliente.email,
                "documento": self.cliente.documento,
            },
            "itens": [
                {
                    "produto": item.produto,
                    "quantidade": item.quantidade,
                    "preco_unitario": f"{item.preco_unitario:.2f}",
                    "subtotal": f"{item.subtotal:.2f}",
                }
                for item in self.itens
            ],
            "valor_total": f"{self.valor_total:.2f}",
            "estado_atual": self.estado_atual.value,
            "criado_em": self.criado_em.isoformat(),
            "codigo_rastreamento": self.codigo_rastreamento,
            "pagamentos": list(self.pagamentos),
            "historico_transicoes": [
                {
                    "estado_anterior": (
                        t.estado_anterior.value if t.estado_anterior is not None else None
                    ),
                    "novo_estado": t.novo_estado.value,
                    "data_hora": t.data_hora.isoformat(),
                    "observacao": t.observacao,
                }
                for t in self.historico_transicoes
            ],
        }

    def formatar_texto(self) -> str:
        linhas = [
            f"=== Resumo do Pedido {self.pedido_id} ===",
            f"Estado Atual: {self.estado_atual.value}",
            f"Criado em:    {self.criado_em.isoformat()}",
            f"Cliente:      {self.cliente.nome} <{self.cliente.email}>",
        ]
        if self.cliente.documento:
            linhas.append(f"Documento:    {self.cliente.documento}")
        if self.codigo_rastreamento:
            linhas.append(f"Rastreamento: {self.codigo_rastreamento}")

        linhas.append("Itens:")
        for item in self.itens:
            linhas.append(
                f"  - {item.produto}: {item.quantidade}x R$ {item.preco_unitario:.2f} "
                f"= R$ {item.subtotal:.2f}"
            )
        linhas.append(f"Valor Total:  R$ {self.valor_total:.2f}")

        linhas.append("Pagamentos:")
        if not self.pagamentos:
            linhas.append("  (nenhum pagamento registrado)")
        else:
            for pag in self.pagamentos:
                linhas.append(
                    f"  - [{pag['tipo_metodo']}] Status={pag['status']} | "
                    f"Original=R$ {pag['valor_original']} | "
                    f"Desconto=R$ {pag['valor_desconto']} | "
                    f"Juros=R$ {pag['valor_juros']} | "
                    f"Final=R$ {pag['valor_final']} | "
                    f"Transação={pag['codigo_transacao'] or 'N/A'}"
                )
                if pag["estorno"]:
                    est = pag["estorno"]
                    linhas.append(
                        f"    Estorno: {est['codigo_estorno']} | "
                        f"R$ {est['valor_estornado']} | {est['metodo_estorno']}"
                    )

        linhas.append("Histórico de Transições:")
        for transicao in self.historico_transicoes:
            anterior = (
                transicao.estado_anterior.value
                if transicao.estado_anterior is not None
                else "INÍCIO"
            )
            linhas.append(
                f"  - {transicao.data_hora.isoformat()} | "
                f"{anterior} -> {transicao.novo_estado.value} | {transicao.observacao}"
            )
        return "\n".join(linhas)

    def __str__(self) -> str:
        return self.formatar_texto()


class Pedido:
    """Entidade principal de pedido com controle estrito de estado e histórico."""

    def __init__(
        self,
        *,
        cliente: Cliente,
        itens: Sequence[ItemPedido],
        criado_em: datetime,
        pedido_id: Optional[str] = None,
        observacao_inicial: str = "Pedido criado.",
    ) -> None:
        if not isinstance(cliente, Cliente):
            raise ErroValidacao("O cliente deve ser uma instância de Cliente.")
        if isinstance(itens, (str, bytes)) or not isinstance(itens, Sequence):
            raise ErroValidacao("Os itens devem ser fornecidos em uma sequência.")
        if not itens:
            raise ErroValidacao("Um pedido deve conter ao menos um item.")
        for item in itens:
            if not isinstance(item, ItemPedido):
                raise ErroValidacao("Todos os elementos de itens devem ser ItemPedido.")

        id_final = (
            _validar_texto_nao_vazio(pedido_id, "pedido_id")
            if pedido_id is not None
            else str(uuid.uuid4())
        )
        obs = _validar_texto_nao_vazio(observacao_inicial, "observacao_inicial")

        self._id = id_final
        self._cliente = cliente
        self._itens: tuple[ItemPedido, ...] = tuple(itens)
        self._valor_total = _arredondar_moeda(
            sum((item.subtotal for item in self._itens), Decimal("0.00"))
        )
        self._estado = EstadoPedido.CRIADO
        self._criado_em = criado_em
        self._codigo_rastreamento: Optional[str] = None
        self._pagamentos: list[Pagamento] = []
        self._historico_transicoes: list[TransicaoEstado] = [
            TransicaoEstado(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                data_hora=criado_em,
                observacao=obs,
            )
        ]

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
        return self._valor_total

    @property
    def estado_atual(self) -> EstadoPedido:
        return self._estado

    @property
    def criado_em(self) -> datetime:
        return self._criado_em

    @property
    def codigo_rastreamento(self) -> Optional[str]:
        return self._codigo_rastreamento

    @property
    def pagamentos(self) -> tuple[Pagamento, ...]:
        return tuple(self._pagamentos)

    @property
    def pagamento_atual(self) -> Optional[Pagamento]:
        return self._pagamentos[-1] if self._pagamentos else None

    @property
    def historico_transicoes(self) -> tuple[TransicaoEstado, ...]:
        return tuple(self._historico_transicoes)

    def transicionar(
        self,
        novo_estado: EstadoPedido,
        data_hora: datetime,
        observacao: str,
    ) -> TransicaoEstado:
        MaquinaEstadosPedido.validar_transicao(self._id, self._estado, novo_estado)
        obs = _validar_texto_nao_vazio(observacao, "observacao")
        registro = TransicaoEstado(
            estado_anterior=self._estado,
            novo_estado=novo_estado,
            data_hora=data_hora,
            observacao=obs,
        )
        self._estado = novo_estado
        self._historico_transicoes.append(registro)
        return registro

    def registrar_pagamento(self, pagamento: Pagamento) -> None:
        self._pagamentos.append(pagamento)

    def definir_rastreamento(self, codigo_rastreamento: str) -> None:
        self._codigo_rastreamento = _validar_texto_nao_vazio(
            codigo_rastreamento, "codigo_rastreamento"
        )

    def gerar_resumo(self) -> ResumoPedido:
        return ResumoPedido(
            pedido_id=self._id,
            cliente=self._cliente,
            itens=self._itens,
            valor_total=self._valor_total,
            estado_atual=self._estado,
            criado_em=self._criado_em,
            codigo_rastreamento=self._codigo_rastreamento,
            pagamentos=tuple(pag.para_dict() for pag in self._pagamentos),
            historico_transicoes=tuple(self._historico_transicoes),
        )


# =============================================================================
# Processador de Pedidos e Pagamentos
# =============================================================================


class ProcessadorPedidos:
    """Fachada principal para criação, pagamento, envio, cancelamento e consulta."""

    def __init__(
        self,
        configuracao: Optional[ConfiguracaoPagamentos] = None,
        relogio: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._configuracao = configuracao or ConfiguracaoPagamentos()
        self._relogio = relogio or (lambda: datetime.now(timezone.utc))
        self._pedidos: dict[str, Pedido] = {}

    @property
    def configuracao(self) -> ConfiguracaoPagamentos:
        return self._configuracao

    def _agora(self) -> datetime:
        agora = self._relogio()
        if agora.tzinfo is None:
            return agora.replace(tzinfo=timezone.utc)
        return agora

    def obter_pedido(self, pedido_id: str) -> Pedido:
        if pedido_id not in self._pedidos:
            raise PedidoNaoEncontradoError(pedido_id)
        return self._pedidos[pedido_id]

    def listar_pedidos(self) -> tuple[Pedido, ...]:
        return tuple(self._pedidos.values())

    def criar_pedido(
        self,
        cliente: Cliente,
        itens: Sequence[ItemPedido],
        pedido_id: Optional[str] = None,
        observacao: str = "Pedido criado.",
    ) -> Pedido:
        if pedido_id is not None and pedido_id in self._pedidos:
            raise ErroValidacao(f"Já existe um pedido cadastrado com o ID '{pedido_id}'.")

        pedido = Pedido(
            cliente=cliente,
            itens=itens,
            criado_em=self._agora(),
            pedido_id=pedido_id,
            observacao_inicial=observacao,
        )
        self._pedidos[pedido.id] = pedido
        return pedido

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo: MetodoPagamento,
        substituir_boleto_pendente: bool = False,
    ) -> Pagamento:
        pedido = self.obter_pedido(pedido_id)
        if not isinstance(metodo, MetodoPagamento):
            raise DadosPagamentoInvalidosError("Método de pagamento inválido.")

        MaquinaEstadosPedido.validar_transicao(
            pedido.id, pedido.estado_atual, EstadoPedido.PAGO
        )
        agora = self._agora()

        pagamento_atual = pedido.pagamento_atual
        if pagamento_atual is not None and pagamento_atual.status == StatusPagamento.PENDENTE:
            vencimento = pagamento_atual.detalhes.get("data_vencimento")
            if isinstance(vencimento, date) and agora.date() > vencimento:
                pagamento_atual.marcar_vencido(agora.date())
            elif substituir_boleto_pendente:
                pagamento_atual.marcar_cancelado(agora, "Substituído por novo pagamento.")
            else:
                raise EstadoPagamentoInvalidoError(
                    f"Pedido '{pedido.id}' já possui um pagamento em aberto "
                    f"(boleto '{pagamento_atual.id}')."
                )

        pagamento = metodo.processar(pedido, self._configuracao, agora)
        pedido.registrar_pagamento(pagamento)

        if pagamento.status == StatusPagamento.CONFIRMADO:
            pedido.transicionar(
                EstadoPedido.PAGO,
                agora,
                observacao=(
                    f"Pagamento confirmado via {pagamento.tipo_metodo.value}. "
                    f"Valor cobrado: R$ {pagamento.valor_final:.2f}. "
                    f"Transação: {pagamento.codigo_transacao}."
                ),
            )
        return pagamento

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        data_compensacao: Optional[date] = None,
    ) -> Pagamento:
        pedido = self.obter_pedido(pedido_id)
        MaquinaEstadosPedido.validar_transicao(
            pedido.id, pedido.estado_atual, EstadoPedido.PAGO
        )

        pagamento = pedido.pagamento_atual
        if pagamento is None or pagamento.tipo_metodo != TipoMetodoPagamento.BOLETO:
            raise EstadoPagamentoInvalidoError(
                f"Pedido '{pedido.id}' não possui boleto registrado para compensação."
            )

        agora = self._agora()
        Boleto.confirmar_compensacao(pagamento, data_compensacao, agora)

        pedido.transicionar(
            EstadoPedido.PAGO,
            agora,
            observacao=(
                f"Boleto compensado. Valor: R$ {pagamento.valor_final:.2f}. "
                f"Transação: {pagamento.codigo_transacao}."
            ),
        )
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        observacao: Optional[str] = None,
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        codigo = _validar_texto_nao_vazio(codigo_rastreamento, "codigo_rastreamento")
        MaquinaEstadosPedido.validar_transicao(
            pedido.id, pedido.estado_atual, EstadoPedido.ENVIADO
        )

        pagamento = pedido.pagamento_atual
        if pagamento is None or pagamento.status != StatusPagamento.CONFIRMADO:
            raise EstadoPagamentoInvalidoError(
                f"Pedido '{pedido.id}' não possui pagamento confirmado para despacho."
            )

        pedido.definir_rastreamento(codigo)
        obs = (
            observacao.strip()
            if observacao and observacao.strip()
            else f"Pedido despachado. Código de rastreamento: {codigo}."
        )
        pedido.transicionar(EstadoPedido.ENVIADO, self._agora(), obs)
        return pedido

    def cancelar_pedido(
        self,
        pedido_id: str,
        motivo: str = "Cancelamento solicitado pelo cliente.",
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        motivo_limpo = _validar_texto_nao_vazio(motivo, "motivo")
        MaquinaEstadosPedido.validar_transicao(
            pedido.id, pedido.estado_atual, EstadoPedido.CANCELADO
        )

        agora = self._agora()
        pagamento = pedido.pagamento_atual

        if pedido.estado_atual == EstadoPedido.PAGO:
            if pagamento is None or pagamento.status != StatusPagamento.CONFIRMADO:
                raise EstadoPagamentoInvalidoError(
                    f"Pedido '{pedido.id}' está marcado como PAGO, mas não possui pagamento confirmado."
                )
            estorno = pagamento.estornar(motivo_limpo, agora)
            pedido.transicionar(
                EstadoPedido.CANCELADO,
                agora,
                observacao=(
                    f"Pedido cancelado após pagamento. Motivo: {motivo_limpo}. "
                    f"Estorno {estorno.codigo_estorno} efetuado "
                    f"(R$ {estorno.valor_estornado:.2f} - {estorno.metodo_estorno})."
                ),
            )
        else:
            if pagamento is not None and pagamento.status == StatusPagamento.PENDENTE:
                pagamento.marcar_cancelado(agora, f"Pedido cancelado: {motivo_limpo}")
            pedido.transicionar(
                EstadoPedido.CANCELADO,
                agora,
                observacao=f"Pedido cancelado antes da confirmação do pagamento. Motivo: {motivo_limpo}.",
            )

        return pedido

    def consultar_resumo(self, pedido_id: str) -> ResumoPedido:
        return self.obter_pedido(pedido_id).gerar_resumo()


# =============================================================================
# Demonstração Executável
# =============================================================================


if __name__ == "__main__":
    processador = ProcessadorPedidos()
    cliente = Cliente(
        nome="Maria Oliveira",
        email="maria.oliveira@exemplo.com",
        documento="529.982.247-25",
    )

    # 1. Fluxo com Pix (desconto à vista + envio + bloqueio de cancelamento após envio)
    pedido_pix = processador.criar_pedido(
        cliente=cliente,
        itens=[
            ItemPedido("Teclado Mecânico", 1, Decimal("400.00")),
            ItemPedido("Mouse Sem Fio", 2, Decimal("150.00")),
        ],
    )
    pag_pix = processador.processar_pagamento(
        pedido_pix.id,
        Pix(chave="529.982.247-25"),
    )
    assert pedido_pix.estado_atual == EstadoPedido.PAGO
    assert pag_pix.valor_final == Decimal("665.00")

    processador.despachar_pedido(pedido_pix.id, "BR123456789PY")
    assert pedido_pix.estado_atual == EstadoPedido.ENVIADO

    try:
        processador.cancelar_pedido(pedido_pix.id, "Desistência")
    except TransicaoEstadoInvalidaError:
        pass

    print(processador.consultar_resumo(pedido_pix.id))
    print()

    # 2. Fluxo com Cartão de Crédito parcelado com juros e cancelamento com estorno
    pedido_cartao = processador.criar_pedido(
        cliente=cliente,
        itens=[ItemPedido("Monitor Ultrawide", 1, Decimal("2000.00"))],
    )
    pag_cartao = processador.processar_pagamento(
        pedido_cartao.id,
        CartaoCredito(
            numero="4532 0151 1283 0366",
            titular="Maria Oliveira",
            validade="12/2029",
            cvv="321",
            parcelas=6,
        ),
    )
    assert pedido_cartao.estado_atual == EstadoPedido.PAGO
    assert pag_cartao.valor_juros > Decimal("0.00")

    processador.cancelar_pedido(pedido_cartao.id, "Solicitação de estorno")
    assert pedido_cartao.estado_atual == EstadoPedido.CANCELADO
    assert pag_cartao.status == StatusPagamento.ESTORNADO

    print(processador.consultar_resumo(pedido_cartao.id))
    print()

    # 3. Fluxo com Boleto: pendência, bloqueio de envio, vencimento e liquidação
    pedido_boleto = processador.criar_pedido(
        cliente=cliente,
        itens=[ItemPedido("Cadeira Ergonômica", 1, Decimal("1200.00"))],
    )
    boleto_1 = processador.processar_pagamento(
        pedido_boleto.id,
        Boleto(dias_vencimento=2),
    )
    assert pedido_boleto.estado_atual == EstadoPedido.CRIADO
    assert boleto_1.status == StatusPagamento.PENDENTE

    try:
        processador.despachar_pedido(pedido_boleto.id, "BR000000000XX")
    except TransicaoEstadoInvalidaError:
        pass

    vencimento_boleto_1 = boleto_1.detalhes["data_vencimento"]
    try:
        processador.confirmar_compensacao_boleto(
            pedido_boleto.id,
            data_compensacao=vencimento_boleto_1 + timedelta(days=1),
        )
    except BoletoVencidoError:
        assert boleto_1.status == StatusPagamento.VENCIDO

    boleto_2 = processador.processar_pagamento(
        pedido_boleto.id,
        Boleto(dias_vencimento=5),
    )
    processador.confirmar_compensacao_boleto(pedido_boleto.id)
    assert boleto_2.status == StatusPagamento.CONFIRMADO
    assert pedido_boleto.estado_atual == EstadoPedido.PAGO

    processador.despachar_pedido(pedido_boleto.id, "BR998877665BR")
    print(processador.consultar_resumo(pedido_boleto.id))
