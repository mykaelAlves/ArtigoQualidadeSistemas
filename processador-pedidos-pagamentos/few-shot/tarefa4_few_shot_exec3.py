"""Sistema de processamento de pedidos e pagamentos."""

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
import hashlib
import re
import uuid


MAX_PARCELAS_CARTAO = 12
PARCELAS_SEM_JUROS = 3
VALOR_MINIMO_PARCELA = 10.0
TAXA_JUROS_MENSAL_CARTAO = 0.02
DESCONTO_PIX = 0.05
PRAZO_VENCIMENTO_BOLETO_DIAS = 3

PADRAO_VALIDADE_CARTAO = re.compile(r"^(0[1-9]|1[0-2])/(\d{2}|\d{4})$")
PADRAO_CVV = re.compile(r"^\d{3,4}$")
PADRAO_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
PADRAO_EMAIL = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
PADRAO_CPF = re.compile(r"^(?:\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})$")
PADRAO_TELEFONE_E164 = re.compile(r"^\+[1-9]\d{9,14}$")
PADRAO_TELEFONE_BR_FORMATADO = re.compile(
    r"^(?:\+?55\s?)?(?:\(\d{2}\)\s?\d{4,5}[-\s]?\d{4}|\d{2}\s?\d{4,5}-\d{4}|\d{2}\s\d{4,5}[-\s]?\d{4})$"
)
PADRAO_TELEFONE_EXPLICITO = re.compile(
    r"^(?:\+[1-9]\d{9,14}|(?:\+?55\s?)?\(?\d{2}\)?\s?\d{4,5}[-\s]?\d{4})$"
)


class EstadoPedido(Enum):
    """Estados possíveis no ciclo de vida de um pedido."""

    CRIADO = "criado"
    PAGO = "pago"
    ENVIADO = "enviado"
    CANCELADO = "cancelado"


class TipoPagamento(Enum):
    """Métodos de pagamento aceitos pelo processador."""

    CARTAO_CREDITO = "cartao_credito"
    PIX = "pix"
    BOLETO = "boleto"


class TipoChavePix(Enum):
    """Tipos suportados de chave Pix."""

    CPF = "cpf"
    EMAIL = "email"
    TELEFONE = "telefone"
    CHAVE_ALEATORIA = "chave_aleatoria"


class StatusPagamento(Enum):
    """Situações possíveis de um registro de pagamento."""

    PENDENTE = "pendente"
    APROVADO = "aprovado"
    VENCIDO = "vencido"
    CANCELADO = "cancelado"
    ESTORNADO = "estornado"


TRANSICOES_PERMITIDAS: dict[EstadoPedido, set[EstadoPedido]] = {
    EstadoPedido.CRIADO: {EstadoPedido.PAGO, EstadoPedido.CANCELADO},
    EstadoPedido.PAGO: {EstadoPedido.ENVIADO, EstadoPedido.CANCELADO},
    EstadoPedido.ENVIADO: set(),
    EstadoPedido.CANCELADO: set(),
}


class ErroProcessadorPedidos(Exception):
    """Exceção base para erros de regra de negócio do processador."""


class PedidoNaoEncontradoError(ErroProcessadorPedidos):
    """Lançada quando o pedido solicitado não está cadastrado."""


class TransicaoEstadoError(ErroProcessadorPedidos):
    """Lançada quando uma transição na máquina de estados é inválida."""


class PagamentoError(ErroProcessadorPedidos):
    """Exceção base para erros no ciclo de vida de pagamentos."""


class ValidacaoPagamentoError(PagamentoError):
    """Lançada quando os dados ou condições de pagamento são inválidos."""


class BoletoVencidoError(PagamentoError):
    """Lançada ao tentar liquidar um boleto após a data de vencimento."""


def _validar_luhn(numero: str) -> bool:
    """Valida o dígito verificador de número de cartão pelo algoritmo de Luhn."""
    if not numero.isdigit() or not (13 <= len(numero) <= 19) or set(numero) == {"0"}:
        return False
    soma = 0
    for indice, caractere in enumerate(reversed(numero)):
        digito = int(caractere)
        if indice % 2 == 1:
            digito *= 2
            if digito > 9:
                digito -= 9
        soma += digito
    return soma % 10 == 0


def _modulo_10(sequencia: str) -> int:
    """Calcula dígito verificador módulo 10 para linha digitável."""
    soma = 0
    multiplicador = 2
    for caractere in reversed(sequencia):
        produto = int(caractere) * multiplicador
        soma += produto // 10 + produto % 10
        multiplicador = 1 if multiplicador == 2 else 2
    resto = soma % 10
    return 0 if resto == 0 else 10 - resto


def _modulo_11_codigo_barras(sequencia: str) -> int:
    """Calcula dígito verificador módulo 11 no padrão FEBRABAN."""
    soma = 0
    peso = 2
    for caractere in reversed(sequencia):
        soma += int(caractere) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - (soma % 11)
    if dv in (0, 10, 11):
        return 1
    return dv


def _gerar_dados_boleto(
    identificador_pedido: str,
    valor: float,
    vencimento: datetime,
    referencia_unica: str,
) -> tuple[str, str]:
    """Gera código de barras (44 dígitos) e linha digitável (47 dígitos)."""
    banco = "001"
    moeda = "9"
    dias_fator = max(0, (vencimento.date() - date(1997, 10, 7)).days)
    if dias_fator >= 10000:
        fator_num = ((dias_fator - 10000) % 9000) + 1000
    else:
        fator_num = dias_fator
    fator = f"{fator_num:04d}"

    valor_centavos = f"{int(round(valor * 100)) % 10_000_000_000:010d}"
    semente = f"{identificador_pedido}:{referencia_unica}".encode("utf-8")
    digest = int(hashlib.sha256(semente).hexdigest(), 16)
    campo_livre = f"{digest % (10 ** 25):025d}"

    sem_dv = f"{banco}{moeda}{fator}{valor_centavos}{campo_livre}"
    dv_geral = str(_modulo_11_codigo_barras(sem_dv))
    codigo_barras = f"{banco}{moeda}{dv_geral}{fator}{valor_centavos}{campo_livre}"

    bloco1 = f"{banco}{moeda}{campo_livre[:5]}"
    bloco2 = campo_livre[5:15]
    bloco3 = campo_livre[15:25]

    campo1 = f"{bloco1[:5]}.{bloco1[5:]}{_modulo_10(bloco1)}"
    campo2 = f"{bloco2[:5]}.{bloco2[5:]}{_modulo_10(bloco2)}"
    campo3 = f"{bloco3[:5]}.{bloco3[5:]}{_modulo_10(bloco3)}"
    campo5 = f"{fator}{valor_centavos}"

    linha_digitavel = f"{campo1} {campo2} {campo3} {dv_geral} {campo5}"
    return codigo_barras, linha_digitavel


@dataclass(frozen=True)
class ItemPedido:
    """Item individual pertencente a um pedido."""

    produto: str
    quantidade: int
    preco_unitario: float

    def __post_init__(self) -> None:
        produto_limpo = self.produto.strip()
        if not produto_limpo:
            raise ValueError("O nome do produto é obrigatório.")
        if isinstance(self.quantidade, bool) or not isinstance(self.quantidade, int):
            raise ValueError("A quantidade do item deve ser um número inteiro.")
        if self.quantidade <= 0:
            raise ValueError("A quantidade do item deve ser positiva.")

        preco_arredondado = round(float(self.preco_unitario), 2)
        if preco_arredondado <= 0:
            raise ValueError("O preço unitário deve ser maior que zero.")

        object.__setattr__(self, "produto", produto_limpo)
        object.__setattr__(self, "preco_unitario", preco_arredondado)

    @property
    def subtotal(self) -> float:
        """Calcula o subtotal do item arredondado para duas casas decimais."""
        return round(self.quantidade * self.preco_unitario, 2)


@dataclass(frozen=True)
class DadosCriacaoPedido:
    """Parâmetros de entrada para criação de um novo pedido."""

    identificador: str
    cliente: str
    itens: Sequence[ItemPedido]
    criado_em: datetime


@dataclass(frozen=True)
class RegistroTransicao:
    """Registro auditável de transição de estado de um pedido."""

    estado_anterior: EstadoPedido | None
    novo_estado: EstadoPedido
    ocorrido_em: datetime
    observacao: str = ""


@dataclass
class RegistroPagamento:
    """Representa uma tentativa ou transação de pagamento vinculada ao pedido."""

    identificador: str
    tipo: TipoPagamento
    valor_original: float
    valor_cobrado: float
    desconto: float
    acrescimo_juros: float
    status: StatusPagamento
    criado_em: datetime
    confirmado_em: datetime | None = None
    codigo_transacao: str | None = None
    parcelas: int | None = None
    valor_parcela: float | None = None
    cartao_mascarado: str | None = None
    chave_pix: str | None = None
    tipo_chave_pix: TipoChavePix | None = None
    codigo_barras: str | None = None
    linha_digitavel: str | None = None
    data_vencimento: datetime | None = None
    estornado_em: datetime | None = None
    codigo_estorno: str | None = None
    valor_estornado: float = 0.0

    def registrar_estorno(self, momento: datetime, codigo_estorno: str) -> None:
        """Efetiva o estorno de um pagamento previamente aprovado."""
        if self.status != StatusPagamento.APROVADO:
            raise PagamentoError("Somente pagamentos aprovados podem ser estornados.")
        self.status = StatusPagamento.ESTORNADO
        self.estornado_em = momento
        self.codigo_estorno = codigo_estorno
        self.valor_estornado = self.valor_cobrado


@dataclass(frozen=True)
class ResumoPagamento:
    """Visão imutável consolidada de um pagamento para consulta."""

    identificador: str
    tipo: TipoPagamento
    status: StatusPagamento
    valor_original: float
    valor_cobrado: float
    desconto: float
    acrescimo_juros: float
    criado_em: datetime
    confirmado_em: datetime | None
    codigo_transacao: str | None
    parcelas: int | None
    valor_parcela: float | None
    cartao_mascarado: str | None
    chave_pix: str | None
    tipo_chave_pix: TipoChavePix | None
    codigo_barras: str | None
    linha_digitavel: str | None
    data_vencimento: datetime | None
    estornado_em: datetime | None
    codigo_estorno: str | None
    valor_estornado: float

    @classmethod
    def from_registro(cls, pagamento: RegistroPagamento) -> "ResumoPagamento":
        """Cria um resumo imutável a partir de um RegistroPagamento."""
        return cls(
            identificador=pagamento.identificador,
            tipo=pagamento.tipo,
            status=pagamento.status,
            valor_original=pagamento.valor_original,
            valor_cobrado=pagamento.valor_cobrado,
            desconto=pagamento.desconto,
            acrescimo_juros=pagamento.acrescimo_juros,
            criado_em=pagamento.criado_em,
            confirmado_em=pagamento.confirmado_em,
            codigo_transacao=pagamento.codigo_transacao,
            parcelas=pagamento.parcelas,
            valor_parcela=pagamento.valor_parcela,
            cartao_mascarado=pagamento.cartao_mascarado,
            chave_pix=pagamento.chave_pix,
            tipo_chave_pix=pagamento.tipo_chave_pix,
            codigo_barras=pagamento.codigo_barras,
            linha_digitavel=pagamento.linha_digitavel,
            data_vencimento=pagamento.data_vencimento,
            estornado_em=pagamento.estornado_em,
            codigo_estorno=pagamento.codigo_estorno,
            valor_estornado=pagamento.valor_estornado,
        )


@dataclass(frozen=True)
class ResumoPedido:
    """Resumo completo de um pedido com seu pagamento e histórico de estados."""

    identificador: str
    cliente: str
    estado_atual: EstadoPedido
    itens: tuple[ItemPedido, ...]
    valor_total: float
    criado_em: datetime
    codigo_rastreamento: str | None
    pagamento_atual: ResumoPagamento | None
    historico_pagamentos: tuple[ResumoPagamento, ...]
    historico_transicoes: tuple[RegistroTransicao, ...]

    def to_dict(self) -> dict[str, object]:
        """Converte o resumo completo para um dicionário serializável."""
        return {
            "identificador": self.identificador,
            "cliente": self.cliente,
            "estado_atual": self.estado_atual.value,
            "valor_total": self.valor_total,
            "criado_em": self.criado_em.isoformat(),
            "codigo_rastreamento": self.codigo_rastreamento,
            "itens": [
                {
                    "produto": item.produto,
                    "quantidade": item.quantidade,
                    "preco_unitario": item.preco_unitario,
                    "subtotal": item.subtotal,
                }
                for item in self.itens
            ],
            "pagamento_atual": (
                self._pagamento_para_dict(self.pagamento_atual)
                if self.pagamento_atual is not None
                else None
            ),
            "historico_transicoes": [
                {
                    "estado_anterior": (
                        transicao.estado_anterior.value
                        if transicao.estado_anterior is not None
                        else None
                    ),
                    "novo_estado": transicao.novo_estado.value,
                    "ocorrido_em": transicao.ocorrido_em.isoformat(),
                    "observacao": transicao.observacao,
                }
                for transicao in self.historico_transicoes
            ],
        }

    @staticmethod
    def _pagamento_para_dict(pagamento: ResumoPagamento) -> dict[str, object]:
        """Formata um ResumoPagamento como dicionário."""
        return {
            "identificador": pagamento.identificador,
            "tipo": pagamento.tipo.value,
            "status": pagamento.status.value,
            "valor_original": pagamento.valor_original,
            "valor_cobrado": pagamento.valor_cobrado,
            "desconto": pagamento.desconto,
            "acrescimo_juros": pagamento.acrescimo_juros,
            "criado_em": pagamento.criado_em.isoformat(),
            "confirmado_em": (
                pagamento.confirmado_em.isoformat()
                if pagamento.confirmado_em is not None
                else None
            ),
            "codigo_transacao": pagamento.codigo_transacao,
            "parcelas": pagamento.parcelas,
            "valor_parcela": pagamento.valor_parcela,
            "cartao_mascarado": pagamento.cartao_mascarado,
            "chave_pix": pagamento.chave_pix,
            "tipo_chave_pix": (
                pagamento.tipo_chave_pix.value
                if pagamento.tipo_chave_pix is not None
                else None
            ),
            "codigo_barras": pagamento.codigo_barras,
            "linha_digitavel": pagamento.linha_digitavel,
            "data_vencimento": (
                pagamento.data_vencimento.isoformat()
                if pagamento.data_vencimento is not None
                else None
            ),
            "estornado_em": (
                pagamento.estornado_em.isoformat()
                if pagamento.estornado_em is not None
                else None
            ),
            "codigo_estorno": pagamento.codigo_estorno,
            "valor_estornado": pagamento.valor_estornado,
        }


@dataclass
class Pedido:
    """Representa um pedido de compra e controla sua máquina de estados."""

    identificador: str
    cliente: str
    itens: tuple[ItemPedido, ...]
    criado_em: datetime
    valor_total: float = field(init=False)
    codigo_rastreamento: str | None = field(default=None, init=False)
    _estado: EstadoPedido = field(default=EstadoPedido.CRIADO, init=False, repr=False)
    _historico: list[RegistroTransicao] = field(
        default_factory=list, init=False, repr=False
    )
    _pagamentos: list[RegistroPagamento] = field(
        default_factory=list, init=False, repr=False
    )

    def __post_init__(self) -> None:
        identificador_limpo = self.identificador.strip()
        cliente_limpo = self.cliente.strip()
        if not identificador_limpo:
            raise ValueError("Identificador do pedido é obrigatório.")
        if not cliente_limpo:
            raise ValueError("Nome do cliente é obrigatório.")
        if not self.itens:
            raise ValueError("O pedido deve conter ao menos um item.")

        self.identificador = identificador_limpo
        self.cliente = cliente_limpo
        self.itens = tuple(self.itens)
        self.valor_total = round(sum(item.subtotal for item in self.itens), 2)
        self._historico.append(
            RegistroTransicao(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                ocorrido_em=self.criado_em,
                observacao="Pedido criado.",
            )
        )

    @property
    def estado(self) -> EstadoPedido:
        """Retorna o estado atual do pedido."""
        return self._estado

    @property
    def historico_transicoes(self) -> tuple[RegistroTransicao, ...]:
        """Retorna uma cópia imutável do histórico de transições."""
        return tuple(self._historico)

    @property
    def pagamentos(self) -> tuple[RegistroPagamento, ...]:
        """Retorna todos os registros de pagamento associados ao pedido."""
        return tuple(self._pagamentos)

    @property
    def pagamento_atual(self) -> RegistroPagamento | None:
        """Retorna o registro de pagamento mais recente do pedido, se houver."""
        return self._pagamentos[-1] if self._pagamentos else None

    def validar_transicao(self, novo_estado: EstadoPedido) -> None:
        """Garante que a transição solicitada é permitida pela máquina de estados."""
        if novo_estado not in TRANSICOES_PERMITIDAS[self._estado]:
            raise TransicaoEstadoError(
                f"Transição inválida de '{self._estado.value}' para "
                f"'{novo_estado.value}' no pedido {self.identificador}."
            )

    def validar_momento(self, momento: datetime) -> None:
        """Impede registros cronologicamente anteriores ao último evento."""
        if self._historico and momento < self._historico[-1].ocorrido_em:
            raise ValueError(
                "A data/hora da operação não pode ser anterior ao último evento do pedido."
            )

    def transicionar(
        self,
        novo_estado: EstadoPedido,
        momento: datetime,
        observacao: str = "",
    ) -> RegistroTransicao:
        """Executa uma transição de estado validada e a registra no histórico."""
        self.validar_transicao(novo_estado)
        self.validar_momento(momento)

        registro = RegistroTransicao(
            estado_anterior=self._estado,
            novo_estado=novo_estado,
            ocorrido_em=momento,
            observacao=observacao.strip(),
        )
        self._estado = novo_estado
        self._historico.append(registro)
        return registro

    def registrar_pagamento(self, pagamento: RegistroPagamento) -> None:
        """Anexa um novo registro de pagamento ao pedido."""
        self._pagamentos.append(pagamento)


class MetodoPagamento(ABC):
    """Interface base para estratégias de validação e cobrança de pagamentos."""

    @property
    @abstractmethod
    def tipo(self) -> TipoPagamento:
        """Identifica o tipo do método de pagamento."""

    @abstractmethod
    def processar(self, pedido: Pedido, momento: datetime) -> RegistroPagamento:
        """Valida os dados do pagamento e gera o registro correspondente."""


@dataclass(frozen=True)
class PagamentoCartaoCredito(MetodoPagamento):
    """Pagamento por cartão de crédito com validação Luhn e parcelamento."""

    titular: str
    numero: str
    validade: str
    cvv: str
    parcelas: int = 1

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.CARTAO_CREDITO

    def processar(self, pedido: Pedido, momento: datetime) -> RegistroPagamento:
        """Valida o cartão, aplica juros se aplicável e aprova o pagamento."""
        if not self.titular.strip():
            raise ValidacaoPagamentoError("Nome do titular do cartão é obrigatório.")

        numero_limpo = self._validar_numero()
        self._validar_validade(momento)
        self._validar_cvv()
        self._validar_parcelas()

        valor_base = pedido.valor_total
        if self.parcelas > PARCELAS_SEM_JUROS:
            fator_juros = (1.0 + TAXA_JUROS_MENSAL_CARTAO) ** self.parcelas
            valor_cobrado = round(valor_base * fator_juros, 2)
            acrescimo_juros = round(valor_cobrado - valor_base, 2)
        else:
            valor_cobrado = valor_base
            acrescimo_juros = 0.0

        valor_parcela = round(valor_cobrado / self.parcelas, 2)
        # Exige valor mínimo por parcela em compras parceladas (2x ou mais)
        if self.parcelas > 1 and valor_parcela < VALOR_MINIMO_PARCELA:
            raise ValidacaoPagamentoError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo "
                f"permitido de R$ {VALOR_MINIMO_PARCELA:.2f}."
            )

        pagamento_id = f"PAG-{uuid.uuid4().hex[:10].upper()}"
        codigo_transacao = f"CRD-{uuid.uuid4().hex[:12].upper()}"
        cartao_mascarado = f"**** **** **** {numero_limpo[-4:]}"

        return RegistroPagamento(
            identificador=pagamento_id,
            tipo=self.tipo,
            valor_original=valor_base,
            valor_cobrado=valor_cobrado,
            desconto=0.0,
            acrescimo_juros=acrescimo_juros,
            status=StatusPagamento.APROVADO,
            criado_em=momento,
            confirmado_em=momento,
            codigo_transacao=codigo_transacao,
            parcelas=self.parcelas,
            valor_parcela=valor_parcela,
            cartao_mascarado=cartao_mascarado,
        )

    def _validar_numero(self) -> str:
        """Normaliza o número do cartão e valida pelo algoritmo de Luhn."""
        numero_limpo = re.sub(r"[\s-]", "", self.numero)
        if not _validar_luhn(numero_limpo):
            raise ValidacaoPagamentoError("Número do cartão de crédito inválido.")
        return numero_limpo

    def _validar_validade(self, referencia: datetime) -> None:
        """Valida o formato MM/AA ou MM/AAAA e verifica se não está vencido."""
        correspondencia = PADRAO_VALIDADE_CARTAO.match(self.validade.strip())
        if correspondencia is None:
            raise ValidacaoPagamentoError(
                "Data de validade inválida. Utilize o formato MM/AA ou MM/AAAA."
            )

        mes = int(correspondencia.group(1))
        ano_texto = correspondencia.group(2)
        ano = 2000 + int(ano_texto) if len(ano_texto) == 2 else int(ano_texto)

        if (ano, mes) < (referencia.year, referencia.month):
            raise ValidacaoPagamentoError("Cartão de crédito vencido.")

    def _validar_cvv(self) -> None:
        """Valida se o código de segurança possui 3 ou 4 dígitos numéricos."""
        if PADRAO_CVV.match(self.cvv.strip()) is None:
            raise ValidacaoPagamentoError("CVV inválido. Deve conter 3 ou 4 dígitos.")

    def _validar_parcelas(self) -> None:
        """Valida o número de parcelas escolhido."""
        if isinstance(self.parcelas, bool) or not isinstance(self.parcelas, int):
            raise ValidacaoPagamentoError("O número de parcelas deve ser inteiro.")
        if not (1 <= self.parcelas <= MAX_PARCELAS_CARTAO):
            raise ValidacaoPagamentoError(
                f"Parcelamento deve estar entre 1 e {MAX_PARCELAS_CARTAO}x."
            )


@dataclass(frozen=True)
class PagamentoPix(MetodoPagamento):
    """Pagamento instantâneo via Pix com desconto à vista."""

    chave_pix: str
    tipo_chave: TipoChavePix | None = None

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.PIX

    def processar(self, pedido: Pedido, momento: datetime) -> RegistroPagamento:
        """Valida a chave Pix, aplica o desconto e confirma instantaneamente."""
        tipo_identificado, chave_normalizada = self._validar_chave()

        valor_base = pedido.valor_total
        desconto = round(valor_base * DESCONTO_PIX, 2)
        valor_cobrado = round(valor_base - desconto, 2)

        pagamento_id = f"PAG-{uuid.uuid4().hex[:10].upper()}"
        codigo_transacao = f"PIX-{uuid.uuid4().hex[:12].upper()}"

        return RegistroPagamento(
            identificador=pagamento_id,
            tipo=self.tipo,
            valor_original=valor_base,
            valor_cobrado=valor_cobrado,
            desconto=desconto,
            acrescimo_juros=0.0,
            status=StatusPagamento.APROVADO,
            criado_em=momento,
            confirmado_em=momento,
            codigo_transacao=codigo_transacao,
            chave_pix=chave_normalizada,
            tipo_chave_pix=tipo_identificado,
        )

    def _validar_chave(self) -> tuple[TipoChavePix, str]:
        """Valida o formato da chave Pix e identifica seu tipo quando omitido."""
        chave_limpa = self.chave_pix.strip()
        if not chave_limpa:
            raise ValidacaoPagamentoError("Chave Pix é obrigatória.")

        if self.tipo_chave is not None:
            return self.tipo_chave, self._validar_por_tipo(chave_limpa, self.tipo_chave)

        if PADRAO_UUID.match(chave_limpa):
            return TipoChavePix.CHAVE_ALEATORIA, chave_limpa.lower()
        if "@" in chave_limpa:
            return TipoChavePix.EMAIL, self._validar_por_tipo(
                chave_limpa, TipoChavePix.EMAIL
            )
        if chave_limpa.startswith("+") or PADRAO_TELEFONE_BR_FORMATADO.match(
            chave_limpa
        ):
            return TipoChavePix.TELEFONE, self._validar_por_tipo(
                chave_limpa, TipoChavePix.TELEFONE
            )
        if PADRAO_CPF.match(chave_limpa):
            return TipoChavePix.CPF, self._validar_por_tipo(
                chave_limpa, TipoChavePix.CPF
            )

        raise ValidacaoPagamentoError(f"Formato de chave Pix inválido: '{chave_limpa}'.")

    def _validar_por_tipo(self, chave: str, tipo: TipoChavePix) -> str:
        """Valida a chave contra o formato esperado do tipo especificado."""
        if tipo == TipoChavePix.CPF:
            if PADRAO_CPF.match(chave) is None:
                raise ValidacaoPagamentoError("Formato de CPF inválido para chave Pix.")
            digitos = re.sub(r"\D", "", chave)
            if len(set(digitos)) == 1:
                raise ValidacaoPagamentoError("CPF inválido para chave Pix.")
            return digitos

        if tipo == TipoChavePix.EMAIL:
            if PADRAO_EMAIL.match(chave) is None:
                raise ValidacaoPagamentoError("Formato de e-mail inválido para chave Pix.")
            return chave.lower()

        if tipo == TipoChavePix.TELEFONE:
            if (
                PADRAO_TELEFONE_E164.match(chave) is None
                and PADRAO_TELEFONE_EXPLICITO.match(chave) is None
            ):
                raise ValidacaoPagamentoError(
                    "Formato de telefone inválido para chave Pix."
                )
            return chave

        if PADRAO_UUID.match(chave) is None:
            raise ValidacaoPagamentoError(
                "Formato de chave aleatória inválido (esperado UUID)."
            )
        return chave.lower()


@dataclass(frozen=True)
class PagamentoBoleto(MetodoPagamento):
    """Pagamento por boleto bancário com compensação assíncrona."""

    dias_vencimento: int = PRAZO_VENCIMENTO_BOLETO_DIAS

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.BOLETO

    def processar(self, pedido: Pedido, momento: datetime) -> RegistroPagamento:
        """Emite o boleto bancário mantendo o pagamento pendente até compensação."""
        if (
            isinstance(self.dias_vencimento, bool)
            or not isinstance(self.dias_vencimento, int)
            or self.dias_vencimento <= 0
        ):
            raise ValidacaoPagamentoError(
                "O prazo de vencimento do boleto deve ser um inteiro positivo."
            )

        pagamento_id = f"PAG-{uuid.uuid4().hex[:10].upper()}"
        vencimento = momento + timedelta(days=self.dias_vencimento)
        codigo_barras, linha_digitavel = _gerar_dados_boleto(
            identificador_pedido=pedido.identificador,
            valor=pedido.valor_total,
            vencimento=vencimento,
            referencia_unica=pagamento_id,
        )

        return RegistroPagamento(
            identificador=pagamento_id,
            tipo=self.tipo,
            valor_original=pedido.valor_total,
            valor_cobrado=pedido.valor_total,
            desconto=0.0,
            acrescimo_juros=0.0,
            status=StatusPagamento.PENDENTE,
            criado_em=momento,
            codigo_barras=codigo_barras,
            linha_digitavel=linha_digitavel,
            data_vencimento=vencimento,
        )


class ProcessadorPedidos:
    """Gerencia criação, pagamento, compensação, despacho e cancelamento de pedidos."""

    def __init__(self) -> None:
        self._pedidos: dict[str, Pedido] = {}

    def criar_pedido(self, dados: DadosCriacaoPedido) -> Pedido:
        """Cria e registra um novo pedido no estado inicial CRIADO."""
        identificador_limpo = dados.identificador.strip()
        if identificador_limpo in self._pedidos:
            raise ValueError(f"Pedido {identificador_limpo} já existe.")

        pedido = Pedido(
            identificador=identificador_limpo,
            cliente=dados.cliente,
            itens=tuple(dados.itens),
            criado_em=dados.criado_em,
        )
        self._pedidos[pedido.identificador] = pedido
        return pedido

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo: MetodoPagamento,
        momento: datetime,
    ) -> RegistroPagamento:
        """Inicia ou aprova o pagamento de um pedido conforme o método escolhido."""
        pedido = self._obter_pedido(pedido_id)
        pedido.validar_transicao(EstadoPedido.PAGO)
        pedido.validar_momento(momento)

        pagamento_atual = pedido.pagamento_atual
        if pagamento_atual is not None and pagamento_atual.status in {
            StatusPagamento.PENDENTE,
            StatusPagamento.APROVADO,
        }:
            raise PagamentoError(
                f"Pedido {pedido.identificador} já possui pagamento "
                f"'{pagamento_atual.status.value}'."
            )

        pagamento = metodo.processar(pedido, momento)
        pedido.registrar_pagamento(pagamento)

        if pagamento.status == StatusPagamento.APROVADO:
            pedido.transicionar(
                EstadoPedido.PAGO,
                momento,
                f"Pagamento aprovado via {metodo.tipo.value} "
                f"(transação {pagamento.codigo_transacao}).",
            )
        return pagamento

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        momento_compensacao: datetime,
    ) -> RegistroPagamento:
        """Liquida um boleto pendente validando o prazo de vencimento."""
        pedido = self._obter_pedido(pedido_id)
        pedido.validar_transicao(EstadoPedido.PAGO)
        pedido.validar_momento(momento_compensacao)

        pagamento = pedido.pagamento_atual
        if (
            pagamento is None
            or pagamento.tipo != TipoPagamento.BOLETO
            or pagamento.status != StatusPagamento.PENDENTE
        ):
            raise PagamentoError(
                f"Pedido {pedido.identificador} não possui boleto pendente para compensação."
            )

        if momento_compensacao < pagamento.criado_em:
            raise ValueError(
                "A data de compensação não pode ser anterior à emissão do boleto."
            )

        if (
            pagamento.data_vencimento is not None
            and momento_compensacao > pagamento.data_vencimento
        ):
            pagamento.status = StatusPagamento.VENCIDO
            raise BoletoVencidoError(
                f"Boleto {pagamento.identificador} venceu em "
                f"{pagamento.data_vencimento.isoformat()}."
            )

        pagamento.status = StatusPagamento.APROVADO
        pagamento.confirmado_em = momento_compensacao
        pagamento.codigo_transacao = f"BOL-{uuid.uuid4().hex[:12].upper()}"

        pedido.transicionar(
            EstadoPedido.PAGO,
            momento_compensacao,
            f"Boleto compensado (transação {pagamento.codigo_transacao}).",
        )
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        momento: datetime,
    ) -> Pedido:
        """Despacha um pedido pago registrando seu código de rastreamento."""
        pedido = self._obter_pedido(pedido_id)
        codigo_limpo = codigo_rastreamento.strip()
        if not codigo_limpo:
            raise ValueError("Código de rastreamento é obrigatório.")

        pedido.validar_transicao(EstadoPedido.ENVIADO)
        pagamento = pedido.pagamento_atual
        if pagamento is None or pagamento.status != StatusPagamento.APROVADO:
            raise PagamentoError(
                f"Pedido {pedido.identificador} não possui pagamento aprovado."
            )

        pedido.transicionar(
            EstadoPedido.ENVIADO,
            momento,
            f"Pedido despachado com código de rastreamento {codigo_limpo}.",
        )
        pedido.codigo_rastreamento = codigo_limpo
        return pedido

    def cancelar_pedido(
        self,
        pedido_id: str,
        momento: datetime,
        motivo: str = "Cancelamento solicitado.",
    ) -> Pedido:
        """Cancela o pedido e executa estorno automático se já estiver pago."""
        pedido = self._obter_pedido(pedido_id)
        motivo_limpo = motivo.strip()
        if not motivo_limpo:
            raise ValueError("O motivo do cancelamento é obrigatório.")

        estado_anterior = pedido.estado
        pedido.validar_transicao(EstadoPedido.CANCELADO)
        pedido.validar_momento(momento)

        pagamento = pedido.pagamento_atual
        if estado_anterior == EstadoPedido.PAGO:
            if pagamento is None or pagamento.status != StatusPagamento.APROVADO:
                raise PagamentoError(
                    f"Pedido pago {pedido.identificador} sem pagamento aprovado para estorno."
                )
            codigo_estorno = f"EST-{uuid.uuid4().hex[:12].upper()}"
            pagamento.registrar_estorno(momento, codigo_estorno)
            observacao = (
                f"Pedido cancelado ({motivo_limpo}). Estorno {codigo_estorno} "
                f"no valor de R$ {pagamento.valor_estornado:.2f} realizado."
            )
        elif pagamento is not None and pagamento.status == StatusPagamento.PENDENTE:
            pagamento.status = StatusPagamento.CANCELADO
            observacao = (
                f"Pedido cancelado ({motivo_limpo}). Pagamento pendente cancelado."
            )
        else:
            observacao = f"Pedido cancelado ({motivo_limpo})."

        pedido.transicionar(EstadoPedido.CANCELADO, momento, observacao)
        return pedido

    def consultar_resumo(self, pedido_id: str) -> ResumoPedido:
        """Retorna um resumo completo e imutável do pedido e seu histórico."""
        pedido = self._obter_pedido(pedido_id)
        historico_pagamentos = tuple(
            ResumoPagamento.from_registro(pagamento) for pagamento in pedido.pagamentos
        )
        pagamento_atual = historico_pagamentos[-1] if historico_pagamentos else None

        return ResumoPedido(
            identificador=pedido.identificador,
            cliente=pedido.cliente,
            estado_atual=pedido.estado,
            itens=pedido.itens,
            valor_total=pedido.valor_total,
            criado_em=pedido.criado_em,
            codigo_rastreamento=pedido.codigo_rastreamento,
            pagamento_atual=pagamento_atual,
            historico_pagamentos=historico_pagamentos,
            historico_transicoes=pedido.historico_transicoes,
        )

    def obter_pedido(self, pedido_id: str) -> Pedido:
        """Retorna a instância do pedido pelo identificador."""
        return self._obter_pedido(pedido_id)

    def _obter_pedido(self, pedido_id: str) -> Pedido:
        """Recupera o pedido pelo identificador ou lança PedidoNaoEncontradoError."""
        identificador_limpo = pedido_id.strip()
        pedido = self._pedidos.get(identificador_limpo)
        if pedido is None:
            raise PedidoNaoEncontradoError(
                f"Pedido '{identificador_limpo}' não encontrado."
            )
        return pedido
