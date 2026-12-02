"""Sistema de processamento de pedidos e pagamentos."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
import re
from typing import Any
import uuid


MAX_PARCELAS_CARTAO = 12
PARCELAS_SEM_JUROS = 3
TAXA_JUROS_MENSAL_CARTAO = 0.02
VALOR_MINIMO_PARCELA = 10.0

DESCONTO_PIX = 0.05

PRAZO_VENCIMENTO_BOLETO_DIAS = 3
CODIGO_BANCO_BOLETO = "341"
MOEDA_BOLETO = "9"
DATA_BASE_BOLETO_ANTIGA = date(1997, 10, 7)
DATA_RESET_BOLETO = date(2025, 2, 22)


class EstadoPedido(Enum):
    """Estados possíveis no ciclo de vida de um pedido."""

    CRIADO = "criado"
    PAGO = "pago"
    ENVIADO = "enviado"
    CANCELADO = "cancelado"


class TipoPagamento(Enum):
    """Métodos de pagamento suportados pelo processador."""

    CARTAO_CREDITO = "cartao_credito"
    PIX = "pix"
    BOLETO = "boleto"


class StatusPagamento(Enum):
    """Situações possíveis de um registro de pagamento."""

    PENDENTE = "pendente"
    CONFIRMADO = "confirmado"
    CANCELADO = "cancelado"
    ESTORNADO = "estornado"
    EXPIRADO = "expirado"


class TipoChavePix(Enum):
    """Formatos aceitos de chave Pix."""

    CPF = "cpf"
    EMAIL = "email"
    TELEFONE = "telefone"
    ALEATORIA = "aleatoria"


TRANSICOES_PERMITIDAS: dict[EstadoPedido, set[EstadoPedido]] = {
    EstadoPedido.CRIADO: {EstadoPedido.PAGO, EstadoPedido.CANCELADO},
    EstadoPedido.PAGO: {EstadoPedido.ENVIADO, EstadoPedido.CANCELADO},
    EstadoPedido.ENVIADO: set(),
    EstadoPedido.CANCELADO: set(),
}


class ErroProcessadorPedidos(Exception):
    """Exceção base para erros de regra de negócio do processador."""


class PedidoNaoEncontradoError(ErroProcessadorPedidos):
    """Lançada quando o pedido solicitado não existe."""


class TransicaoEstadoError(ErroProcessadorPedidos):
    """Lançada quando uma transição de estado do pedido não é permitida."""


class ErroPagamento(ErroProcessadorPedidos):
    """Exceção base para falhas de validação ou processamento de pagamento."""


class DadosCartaoError(ErroPagamento):
    """Lançada quando os dados ou condições do cartão de crédito são inválidos."""


class ChavePixError(ErroPagamento):
    """Lançada quando a chave Pix possui formato inválido."""


class BoletoVencidoError(ErroPagamento):
    """Lançada ao tentar liquidar um boleto após a data de vencimento."""


def _gerar_codigo(prefixo: str) -> str:
    """Gera um código identificador único com o prefixo informado."""
    return f"{prefixo}-{uuid.uuid4().hex[:12].upper()}"


def _validar_luhn(digitos: str) -> bool:
    """Valida uma sequência numérica pelo algoritmo de Luhn."""
    soma = 0
    for indice, caractere in enumerate(reversed(digitos)):
        valor = int(caractere)
        if indice % 2 == 1:
            valor *= 2
            if valor > 9:
                valor -= 9
        soma += valor
    return soma % 10 == 0


def _validar_cpf(cpf: str) -> bool:
    """Valida os dígitos verificadores de um CPF com 11 dígitos."""
    if len(cpf) != 11 or not cpf.isdigit() or len(set(cpf)) == 1:
        return False

    soma_primeiro = sum(int(cpf[i]) * (10 - i) for i in range(9))
    digito_um = (soma_primeiro * 10) % 11
    if digito_um == 10:
        digito_um = 0
    if digito_um != int(cpf[9]):
        return False

    soma_segundo = sum(int(cpf[i]) * (11 - i) for i in range(10))
    digito_dois = (soma_segundo * 10) % 11
    if digito_dois == 10:
        digito_dois = 0
    return digito_dois == int(cpf[10])


def _identificar_e_validar_chave_pix(chave: str) -> tuple[TipoChavePix, str]:
    """Identifica o tipo da chave Pix, valida seu formato e normaliza o valor."""
    chave_limpa = chave.strip()
    if not chave_limpa:
        raise ChavePixError("A chave Pix é obrigatória.")

    padrao_uuid = (
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
        r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )
    if re.fullmatch(padrao_uuid, chave_limpa):
        return TipoChavePix.ALEATORIA, chave_limpa.lower()

    if "@" in chave_limpa:
        padrao_email = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
        if (
            len(chave_limpa) <= 77
            and ".." not in chave_limpa
            and re.fullmatch(padrao_email, chave_limpa)
        ):
            return TipoChavePix.EMAIL, chave_limpa.lower()
        raise ChavePixError("Chave Pix de e-mail inválida.")

    if chave_limpa.startswith("+"):
        telefone = re.sub(r"[\s()-]+", "", chave_limpa)
        if re.fullmatch(r"^\+[1-9]\d{9,14}$", telefone):
            if telefone.startswith("+55") and len(telefone) not in {13, 14}:
                raise ChavePixError("Telefone brasileiro da chave Pix inválido.")
            return TipoChavePix.TELEFONE, telefone
        raise ChavePixError("Telefone da chave Pix inválido. Use o formato E.164.")

    if re.fullmatch(r"^\(\d{2}\)\s?\d{4,5}-?\d{4}$", chave_limpa):
        telefone = "+55" + re.sub(r"\D", "", chave_limpa)
        return TipoChavePix.TELEFONE, telefone

    if re.fullmatch(r"^(\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})$", chave_limpa):
        cpf = re.sub(r"\D", "", chave_limpa)
        if _validar_cpf(cpf):
            return TipoChavePix.CPF, cpf
        raise ChavePixError("CPF da chave Pix inválido.")

    raise ChavePixError(
        "Chave Pix inválida. Informe CPF, e-mail, telefone ou chave aleatória."
    )


def _modulo_10(bloco: str) -> int:
    """Calcula dígito verificador pelo módulo 10 no padrão Febraban."""
    soma = 0
    multiplicador = 2
    for caractere in reversed(bloco):
        produto = int(caractere) * multiplicador
        if produto >= 10:
            produto = (produto // 10) + (produto % 10)
        soma += produto
        multiplicador = 1 if multiplicador == 2 else 2
    resto = soma % 10
    return 0 if resto == 0 else 10 - resto


def _modulo_11_boleto(bloco: str) -> int:
    """Calcula o dígito verificador geral do código de barras no módulo 11."""
    soma = 0
    peso = 2
    for caractere in reversed(bloco):
        soma += int(caractere) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - (soma % 11)
    if dv in {0, 10, 11}:
        return 1
    return dv


def _calcular_fator_vencimento(data_vencimento: date) -> str:
    """Calcula o fator de vencimento de 4 dígitos para boleto bancário."""
    if data_vencimento >= DATA_RESET_BOLETO:
        fator = 1000 + (data_vencimento - DATA_RESET_BOLETO).days
        if fator > 9999:
            fator = 1000 + ((fator - 1000) % 9000)
    else:
        fator = max(0, (data_vencimento - DATA_BASE_BOLETO_ANTIGA).days)
    return f"{fator:04d}"


def _gerar_dados_boleto(valor: float, data_vencimento: date) -> tuple[str, str]:
    """Gera código de barras e linha digitável válidos para o boleto."""
    valor_centavos = round(valor * 100)
    valor_str = f"{valor_centavos:010d}"[-10:]
    fator_str = _calcular_fator_vencimento(data_vencimento)
    campo_livre = f"{uuid.uuid4().int % (10**25):025d}"

    sem_dv = f"{CODIGO_BANCO_BOLETO}{MOEDA_BOLETO}{fator_str}{valor_str}{campo_livre}"
    dv_geral = _modulo_11_boleto(sem_dv)
    codigo_barras = f"{sem_dv[:4]}{dv_geral}{sem_dv[4:]}"

    bloco_1 = f"{CODIGO_BANCO_BOLETO}{MOEDA_BOLETO}{campo_livre[:5]}"
    campo_1 = f"{bloco_1}{_modulo_10(bloco_1)}"

    bloco_2 = campo_livre[5:15]
    campo_2 = f"{bloco_2}{_modulo_10(bloco_2)}"

    bloco_3 = campo_livre[15:25]
    campo_3 = f"{bloco_3}{_modulo_10(bloco_3)}"

    linha_digitavel = (
        f"{campo_1[:5]}.{campo_1[5:]} "
        f"{campo_2[:5]}.{campo_2[5:]} "
        f"{campo_3[:5]}.{campo_3[5:]} "
        f"{dv_geral} "
        f"{fator_str}{valor_str}"
    )
    return codigo_barras, linha_digitavel


@dataclass(frozen=True)
class ItemPedido:
    """Representa um item componente de um pedido."""

    produto: str
    quantidade: int
    preco_unitario: float

    @property
    def subtotal(self) -> float:
        """Calcula o subtotal do item."""
        return round(self.quantidade * self.preco_unitario, 2)


@dataclass(frozen=True)
class DadosPedido:
    """Parâmetros de entrada para criação de um novo pedido."""

    identificador: str
    cliente: str
    itens: list[ItemPedido]
    criado_em: datetime | None = None


@dataclass(frozen=True)
class RegistroTransicao:
    """Registra uma mudança de estado no histórico do pedido."""

    estado_anterior: EstadoPedido | None
    estado_novo: EstadoPedido
    data_hora: datetime
    observacao: str


@dataclass(frozen=True)
class BoletoBancario:
    """Representa os dados bancários de um boleto emitido."""

    codigo_barras: str
    linha_digitavel: str
    data_vencimento: date

    def esta_vencido(self, referencia: datetime | date) -> bool:
        """Verifica se o boleto ultrapassou a data de vencimento."""
        data_ref = referencia.date() if isinstance(referencia, datetime) else referencia
        return data_ref > self.data_vencimento


@dataclass
class RegistroPagamento:
    """Armazena informações, valores e status de um pagamento."""

    identificador: str
    metodo: TipoPagamento
    status: StatusPagamento
    valor_original: float
    valor_final: float
    criado_em: datetime
    desconto: float = 0.0
    acrescimo_juros: float = 0.0
    codigo_transacao: str | None = None
    confirmado_em: datetime | None = None
    codigo_estorno: str | None = None
    estornado_em: datetime | None = None
    valor_estornado: float = 0.0
    boleto: BoletoBancario | None = None
    detalhes: dict[str, Any] = field(default_factory=dict)

    def estornar(self, momento: datetime) -> str:
        """Executa o estorno de um pagamento confirmado e retorna o código."""
        if self.status != StatusPagamento.CONFIRMADO:
            raise ErroPagamento("Apenas pagamentos confirmados podem ser estornados.")
        codigo = _gerar_codigo("EST")
        self.status = StatusPagamento.ESTORNADO
        self.estornado_em = momento
        self.codigo_estorno = codigo
        self.valor_estornado = self.valor_final
        return codigo


class MetodoPagamento(ABC):
    """Classe base abstrata para estratégias de pagamento."""

    @abstractmethod
    def processar(self, valor_original: float, momento: datetime) -> RegistroPagamento:
        """Valida e processa o pagamento para o valor e instante informados."""


@dataclass(frozen=True)
class PagamentoCartaoCredito(MetodoPagamento):
    """Estratégia de pagamento via cartão de crédito com parcelamento e juros."""

    numero: str
    validade: str
    cvv: str
    parcelas: int = 1
    titular: str | None = None

    def processar(self, valor_original: float, momento: datetime) -> RegistroPagamento:
        """Valida o cartão, calcula parcelamento/juros e confirma a cobrança."""
        if valor_original <= 0:
            raise ErroPagamento("O valor do pagamento deve ser positivo.")

        digitos_cartao = self._validar_dados_cartao(momento)
        if not 1 <= self.parcelas <= MAX_PARCELAS_CARTAO:
            raise DadosCartaoError(
                f"Número de parcelas deve estar entre 1 e {MAX_PARCELAS_CARTAO}."
            )

        if self.parcelas > PARCELAS_SEM_JUROS:
            fator_juros = (1.0 + TAXA_JUROS_MENSAL_CARTAO) ** self.parcelas
            valor_final = round(valor_original * fator_juros, 2)
            acrescimo_juros = round(valor_final - valor_original, 2)
        else:
            valor_final = round(valor_original, 2)
            acrescimo_juros = 0.0

        valor_parcela = round(valor_final / self.parcelas, 2)
        if valor_parcela < VALOR_MINIMO_PARCELA:
            raise DadosCartaoError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo "
                f"permitido de R$ {VALOR_MINIMO_PARCELA:.2f}."
            )

        detalhes: dict[str, Any] = {
            "ultimos_digitos": digitos_cartao[-4:],
            "cartao_mascarado": f"**** **** **** {digitos_cartao[-4:]}",
            "parcelas": self.parcelas,
            "valor_parcela": valor_parcela,
            "sem_juros": acrescimo_juros == 0.0,
        }
        if self.titular is not None:
            detalhes["titular"] = self.titular.strip()

        return RegistroPagamento(
            identificador=_gerar_codigo("PAG"),
            metodo=TipoPagamento.CARTAO_CREDITO,
            status=StatusPagamento.CONFIRMADO,
            valor_original=round(valor_original, 2),
            valor_final=valor_final,
            criado_em=momento,
            acrescimo_juros=acrescimo_juros,
            codigo_transacao=_gerar_codigo("CC"),
            confirmado_em=momento,
            detalhes=detalhes,
        )

    def _validar_dados_cartao(self, momento: datetime) -> str:
        """Valida titular, número (Luhn), data de validade e CVV do cartão."""
        if self.titular is not None and not self.titular.strip():
            raise DadosCartaoError("O nome do titular do cartão não pode ser vazio.")

        digitos = re.sub(r"[\s-]+", "", self.numero.strip())
        if not digitos.isdigit() or not 13 <= len(digitos) <= 19:
            raise DadosCartaoError(
                "Número do cartão deve conter entre 13 e 19 dígitos."
            )
        if len(set(digitos)) == 1 and digitos[0] == "0":
            raise DadosCartaoError("Número do cartão inválido.")
        if not _validar_luhn(digitos):
            raise DadosCartaoError("Número do cartão inválido pelo dígito verificador.")

        match_validade = re.fullmatch(
            r"^(0?[1-9]|1[0-2])/(\d{2}|\d{4})$", self.validade.strip()
        )
        if match_validade is None:
            raise DadosCartaoError(
                "Data de validade inválida. Use o formato MM/AA ou MM/AAAA."
            )
        mes = int(match_validade.group(1))
        ano_str = match_validade.group(2)
        ano = 2000 + int(ano_str) if len(ano_str) == 2 else int(ano_str)
        if (ano, mes) < (momento.year, momento.month):
            raise DadosCartaoError("Cartão de crédito expirado.")

        cvv_limpo = self.cvv.strip()
        if not cvv_limpo.isdigit() or len(cvv_limpo) not in {3, 4}:
            raise DadosCartaoError("CVV deve conter 3 ou 4 dígitos numéricos.")

        return digitos


@dataclass(frozen=True)
class PagamentoPix(MetodoPagamento):
    """Estratégia de pagamento instantâneo via Pix com desconto à vista."""

    chave: str

    def processar(self, valor_original: float, momento: datetime) -> RegistroPagamento:
        """Valida a chave Pix, aplica o desconto e confirma instantaneamente."""
        if valor_original <= 0:
            raise ErroPagamento("O valor do pagamento deve ser positivo.")

        tipo_chave, chave_normalizada = _identificar_e_validar_chave_pix(self.chave)
        desconto = round(valor_original * DESCONTO_PIX, 2)
        valor_final = round(valor_original - desconto, 2)

        return RegistroPagamento(
            identificador=_gerar_codigo("PAG"),
            metodo=TipoPagamento.PIX,
            status=StatusPagamento.CONFIRMADO,
            valor_original=round(valor_original, 2),
            valor_final=valor_final,
            criado_em=momento,
            desconto=desconto,
            codigo_transacao=_gerar_codigo("PIX"),
            confirmado_em=momento,
            detalhes={
                "tipo_chave": tipo_chave.value,
                "chave_pix": chave_normalizada,
                "percentual_desconto": DESCONTO_PIX,
            },
        )


@dataclass(frozen=True)
class PagamentoBoleto(MetodoPagamento):
    """Estratégia de pagamento via boleto bancário sujeito a compensação."""

    dias_vencimento: int = PRAZO_VENCIMENTO_BOLETO_DIAS

    def processar(self, valor_original: float, momento: datetime) -> RegistroPagamento:
        """Emite boleto com código de barras, linha digitável e vencimento."""
        if valor_original <= 0:
            raise ErroPagamento("O valor do pagamento deve ser positivo.")
        if self.dias_vencimento <= 0:
            raise ValueError("O prazo de vencimento do boleto deve ser positivo.")

        data_vencimento = (momento + timedelta(days=self.dias_vencimento)).date()
        codigo_barras, linha_digitavel = _gerar_dados_boleto(
            valor_original, data_vencimento
        )
        boleto = BoletoBancario(
            codigo_barras=codigo_barras,
            linha_digitavel=linha_digitavel,
            data_vencimento=data_vencimento,
        )

        return RegistroPagamento(
            identificador=_gerar_codigo("PAG"),
            metodo=TipoPagamento.BOLETO,
            status=StatusPagamento.PENDENTE,
            valor_original=round(valor_original, 2),
            valor_final=round(valor_original, 2),
            criado_em=momento,
            boleto=boleto,
            detalhes={
                "codigo_barras": codigo_barras,
                "linha_digitavel": linha_digitavel,
                "data_vencimento": data_vencimento.isoformat(),
            },
        )


@dataclass
class Pedido:
    """Representa um pedido com itens, pagamentos e histórico de estados."""

    identificador: str
    cliente: str
    itens: list[ItemPedido]
    criado_em: datetime
    estado: EstadoPedido = EstadoPedido.CRIADO
    historico_transicoes: list[RegistroTransicao] = field(default_factory=list)
    pagamentos: list[RegistroPagamento] = field(default_factory=list)
    codigo_rastreamento: str | None = None
    despachado_em: datetime | None = None

    @property
    def valor_total(self) -> float:
        """Calcula o valor total somando os subtotais de todos os itens."""
        return round(sum(item.subtotal for item in self.itens), 2)

    @property
    def pagamento_atual(self) -> RegistroPagamento | None:
        """Retorna o registro de pagamento mais recente do pedido."""
        return self.pagamentos[-1] if self.pagamentos else None

    def validar_transicao(self, novo_estado: EstadoPedido) -> None:
        """Garante que a transição desejada é permitida pela máquina de estados."""
        if novo_estado not in TRANSICOES_PERMITIDAS[self.estado]:
            raise TransicaoEstadoError(
                f"Transição inválida de '{self.estado.value}' para "
                f"'{novo_estado.value}'."
            )

    def alterar_estado(
        self,
        novo_estado: EstadoPedido,
        momento: datetime,
        observacao: str,
    ) -> None:
        """Executa a mudança de estado e registra a entrada no histórico."""
        self.validar_transicao(novo_estado)
        estado_anterior = self.estado
        self.estado = novo_estado
        self.historico_transicoes.append(
            RegistroTransicao(
                estado_anterior=estado_anterior,
                estado_novo=novo_estado,
                data_hora=momento,
                observacao=observacao,
            )
        )


class ProcessadorPedidos:
    """Gerencia o ciclo de vida, pagamentos, despachos e estornos de pedidos."""

    def __init__(self) -> None:
        self._pedidos: dict[str, Pedido] = {}

    def criar_pedido(self, dados: DadosPedido) -> Pedido:
        """Cria e armazena um novo pedido validando identificador, cliente e itens."""
        identificador = dados.identificador.strip()
        if not identificador:
            raise ValueError("O identificador do pedido é obrigatório.")
        if identificador in self._pedidos:
            raise ValueError(f"Pedido '{identificador}' já existe.")

        cliente = dados.cliente.strip()
        if not cliente:
            raise ValueError("O cliente do pedido é obrigatório.")
        if not dados.itens:
            raise ValueError("O pedido deve conter ao menos um item.")

        itens_validados = self._validar_itens(dados.itens)
        instante = dados.criado_em if dados.criado_em is not None else datetime.now()

        pedido = Pedido(
            identificador=identificador,
            cliente=cliente,
            itens=itens_validados,
            criado_em=instante,
            historico_transicoes=[
                RegistroTransicao(
                    estado_anterior=None,
                    estado_novo=EstadoPedido.CRIADO,
                    data_hora=instante,
                    observacao="Pedido criado.",
                )
            ],
        )
        self._pedidos[identificador] = pedido
        return pedido

    def processar_pagamento(
        self,
        identificador_pedido: str,
        metodo: MetodoPagamento,
        momento: datetime | None = None,
    ) -> RegistroPagamento:
        """Inicia ou conclui o pagamento de um pedido conforme o método escolhido."""
        pedido = self._buscar_pedido(identificador_pedido)
        pedido.validar_transicao(EstadoPedido.PAGO)

        instante = momento if momento is not None else datetime.now()
        self._validar_cronologia_pedido(pedido, instante)

        registro = metodo.processar(pedido.valor_total, instante)

        pagamento_anterior = pedido.pagamento_atual
        if (
            pagamento_anterior is not None
            and pagamento_anterior.status == StatusPagamento.PENDENTE
        ):
            pagamento_anterior.status = StatusPagamento.CANCELADO

        pedido.pagamentos.append(registro)
        if registro.status == StatusPagamento.CONFIRMADO:
            pedido.alterar_estado(
                EstadoPedido.PAGO,
                instante,
                (
                    f"Pagamento confirmado via {registro.metodo.value} "
                    f"({registro.codigo_transacao})."
                ),
            )
        return registro

    def confirmar_compensacao_boleto(
        self,
        identificador_pedido: str,
        codigo_barras_ou_linha: str | None = None,
        momento: datetime | None = None,
    ) -> RegistroPagamento:
        """Confirma a liquidação de um boleto pendente dentro do prazo de validade."""
        pedido = self._buscar_pedido(identificador_pedido)
        pedido.validar_transicao(EstadoPedido.PAGO)

        pagamento = pedido.pagamento_atual
        if (
            pagamento is None
            or pagamento.metodo != TipoPagamento.BOLETO
            or pagamento.status != StatusPagamento.PENDENTE
            or pagamento.boleto is None
        ):
            raise ErroPagamento("Não há boleto pendente para compensação neste pedido.")

        if codigo_barras_ou_linha is not None:
            codigo_informado = re.sub(r"[\s.]+", "", codigo_barras_ou_linha.strip())
            linha_limpa = re.sub(r"[\s.]+", "", pagamento.boleto.linha_digitavel)
            if not codigo_informado or codigo_informado not in {
                pagamento.boleto.codigo_barras,
                linha_limpa,
            }:
                raise ErroPagamento(
                    "Código de barras ou linha digitável não corresponde ao boleto."
                )

        instante = momento if momento is not None else datetime.now()
        if instante < pagamento.criado_em:
            raise ValueError(
                "A data/hora da compensação não pode ser anterior à emissão do boleto."
            )

        if pagamento.boleto.esta_vencido(instante):
            pagamento.status = StatusPagamento.EXPIRADO
            raise BoletoVencidoError(
                f"Boleto vencido em {pagamento.boleto.data_vencimento.isoformat()}."
            )

        pagamento.status = StatusPagamento.CONFIRMADO
        pagamento.confirmado_em = instante
        pagamento.codigo_transacao = _gerar_codigo("BOL")

        pedido.alterar_estado(
            EstadoPedido.PAGO,
            instante,
            f"Compensação de boleto confirmada ({pagamento.codigo_transacao}).",
        )
        return pagamento

    def despachar_pedido(
        self,
        identificador_pedido: str,
        codigo_rastreamento: str,
        momento: datetime | None = None,
    ) -> Pedido:
        """Registra o envio de um pedido pago com código de rastreamento."""
        codigo_limpo = codigo_rastreamento.strip()
        if not codigo_limpo:
            raise ValueError("O código de rastreamento é obrigatório.")

        pedido = self._buscar_pedido(identificador_pedido)
        pedido.validar_transicao(EstadoPedido.ENVIADO)

        instante = momento if momento is not None else datetime.now()
        self._validar_cronologia_pedido(pedido, instante)

        pedido.codigo_rastreamento = codigo_limpo
        pedido.despachado_em = instante
        pedido.alterar_estado(
            EstadoPedido.ENVIADO,
            instante,
            f"Pedido despachado com código de rastreamento '{codigo_limpo}'.",
        )
        return pedido

    def cancelar_pedido(
        self,
        identificador_pedido: str,
        motivo: str = "Cancelamento solicitado.",
        momento: datetime | None = None,
    ) -> Pedido:
        """Cancela o pedido e aciona o estorno caso o pagamento já esteja confirmado."""
        motivo_limpo = motivo.strip()
        if not motivo_limpo:
            raise ValueError("O motivo do cancelamento não pode ser vazio.")

        pedido = self._buscar_pedido(identificador_pedido)
        pedido.validar_transicao(EstadoPedido.CANCELADO)

        instante = momento if momento is not None else datetime.now()
        self._validar_cronologia_pedido(pedido, instante)

        pagamento = pedido.pagamento_atual
        if pedido.estado == EstadoPedido.PAGO and pagamento is not None:
            codigo_estorno = pagamento.estornar(instante)
            observacao = (
                f"Pedido cancelado ({motivo_limpo}). Estorno '{codigo_estorno}' "
                f"de R$ {pagamento.valor_estornado:.2f} via {pagamento.metodo.value}."
            )
        elif pagamento is not None and pagamento.status == StatusPagamento.PENDENTE:
            pagamento.status = StatusPagamento.CANCELADO
            observacao = (
                f"Pedido cancelado ({motivo_limpo}); pagamento pendente invalidado."
            )
        else:
            observacao = f"Pedido cancelado ({motivo_limpo})."

        pedido.alterar_estado(EstadoPedido.CANCELADO, instante, observacao)
        return pedido

    def obter_pedido(self, identificador_pedido: str) -> Pedido:
        """Retorna a instância do pedido correspondente ao identificador."""
        return self._buscar_pedido(identificador_pedido)

    def consultar_resumo_pedido(self, identificador_pedido: str) -> dict[str, Any]:
        """Consolida os dados completos do pedido, pagamento e histórico de estados."""
        pedido = self._buscar_pedido(identificador_pedido)
        return {
            "identificador": pedido.identificador,
            "cliente": pedido.cliente,
            "criado_em": pedido.criado_em.isoformat(),
            "estado_atual": pedido.estado.value,
            "valor_total": pedido.valor_total,
            "codigo_rastreamento": pedido.codigo_rastreamento,
            "despachado_em": (
                pedido.despachado_em.isoformat()
                if pedido.despachado_em is not None
                else None
            ),
            "itens": [
                {
                    "produto": item.produto,
                    "quantidade": item.quantidade,
                    "preco_unitario": item.preco_unitario,
                    "subtotal": item.subtotal,
                }
                for item in pedido.itens
            ],
            "pagamento": self._formatar_resumo_pagamento(pedido.pagamento_atual),
            "historico_estados": [
                {
                    "estado_anterior": (
                        transicao.estado_anterior.value
                        if transicao.estado_anterior is not None
                        else None
                    ),
                    "estado_novo": transicao.estado_novo.value,
                    "data_hora": transicao.data_hora.isoformat(),
                    "observacao": transicao.observacao,
                }
                for transicao in pedido.historico_transicoes
            ],
        }

    def _buscar_pedido(self, identificador: str) -> Pedido:
        """Recupera um pedido pelo identificador ou lança exceção."""
        chave = identificador.strip()
        pedido = self._pedidos.get(chave)
        if pedido is None:
            raise PedidoNaoEncontradoError(f"Pedido '{chave}' não encontrado.")
        return pedido

    def _validar_itens(self, itens: list[ItemPedido]) -> list[ItemPedido]:
        """Valida e normaliza os itens de um pedido."""
        itens_validados: list[ItemPedido] = []
        for item in itens:
            produto = item.produto.strip()
            if not produto:
                raise ValueError("O nome do produto é obrigatório.")
            if item.quantidade <= 0:
                raise ValueError("A quantidade do item deve ser positiva.")
            if item.preco_unitario <= 0:
                raise ValueError("O preço unitário do item deve ser positivo.")
            itens_validados.append(
                ItemPedido(
                    produto=produto,
                    quantidade=item.quantidade,
                    preco_unitario=item.preco_unitario,
                )
            )
        return itens_validados

    def _validar_cronologia_pedido(self, pedido: Pedido, momento: datetime) -> None:
        """Impede operações com data/hora anterior à última movimentação do pedido."""
        ultima_data = pedido.historico_transicoes[-1].data_hora
        if momento < ultima_data:
            raise ValueError(
                "A data/hora da operação não pode ser anterior ao último evento do pedido."
            )

    def _formatar_resumo_pagamento(
        self, pagamento: RegistroPagamento | None
    ) -> dict[str, Any] | None:
        """Formata os dados do pagamento atual para exibição no resumo."""
        if pagamento is None:
            return None

        resumo: dict[str, Any] = {
            "identificador": pagamento.identificador,
            "metodo": pagamento.metodo.value,
            "status": pagamento.status.value,
            "valor_original": pagamento.valor_original,
            "desconto": pagamento.desconto,
            "acrescimo_juros": pagamento.acrescimo_juros,
            "valor_final": pagamento.valor_final,
            "codigo_transacao": pagamento.codigo_transacao,
            "criado_em": pagamento.criado_em.isoformat(),
            "confirmado_em": (
                pagamento.confirmado_em.isoformat()
                if pagamento.confirmado_em is not None
                else None
            ),
            "codigo_estorno": pagamento.codigo_estorno,
            "estornado_em": (
                pagamento.estornado_em.isoformat()
                if pagamento.estornado_em is not None
                else None
            ),
            "valor_estornado": pagamento.valor_estornado,
            "detalhes": dict(pagamento.detalhes),
        }
        if pagamento.boleto is not None:
            resumo["boleto"] = {
                "codigo_barras": pagamento.boleto.codigo_barras,
                "linha_digitavel": pagamento.boleto.linha_digitavel,
                "data_vencimento": pagamento.boleto.data_vencimento.isoformat(),
            }
        return resumo
