from __future__ import annotations

import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any, Optional

CENTAVO = Decimal("0.01")


# =============================================================================
# Exceções de Domínio
# =============================================================================


class ProcessadorPedidosError(Exception):
    """Exceção base para todos os erros do processador de pedidos e pagamentos."""


class ValidacaoDominioError(ProcessadorPedidosError):
    """Erro lançado quando dados de entrada violam invariantes do domínio."""


class PedidoNaoEncontradoError(ProcessadorPedidosError):
    """Erro lançado quando o identificador do pedido não existe no repositório."""


class PedidoDuplicadoError(ProcessadorPedidosError):
    """Erro lançado ao tentar criar um pedido com identificador já existente."""


class TransicaoEstadoInvalidaError(ProcessadorPedidosError):
    """Erro lançado quando uma transição viola a máquina de estados do pedido."""

    def __init__(self, estado_atual: EstadoPedido, novo_estado: EstadoPedido) -> None:
        self.estado_atual = estado_atual
        self.novo_estado = novo_estado
        super().__init__(
            f"Transição de estado inválida: '{estado_atual.value}' -> '{novo_estado.value}'."
        )


class PagamentoError(ProcessadorPedidosError):
    """Exceção base para falhas relacionadas a pagamentos e estornos."""


class DadosCartaoInvalidoError(PagamentoError):
    """Erro lançado para número (Luhn), validade ou CVV inválidos no cartão."""


class CartaoExpiradoError(DadosCartaoInvalidoError):
    """Erro lançado quando o cartão de crédito está com a validade expirada."""


class ParcelamentoInvalidoError(PagamentoError):
    """Erro lançado quando o parcelamento excede limites ou viola valor mínimo."""


class ChavePixInvalidaError(PagamentoError):
    """Erro lançado quando a chave Pix não corresponde a nenhum formato válido."""


class DadosBoletoInvalidoError(PagamentoError):
    """Erro lançado quando parâmetros de emissão de boleto são inválidos."""


class BoletoVencidoError(PagamentoError):
    """Erro lançado ao tentar liquidar um boleto após a data de vencimento."""


class PagamentoPendenteError(PagamentoError):
    """Erro lançado ao iniciar novo pagamento enquanto há boleto pendente válido."""


class OperacaoPagamentoInvalidaError(PagamentoError):
    """Erro lançado em operações incompatíveis com o status/tipo do pagamento."""


class EstornoError(PagamentoError):
    """Erro lançado quando não é possível realizar o estorno do pagamento."""


# =============================================================================
# Enumerações e Utilitários
# =============================================================================


class EstadoPedido(str, Enum):
    CRIADO = "CRIADO"
    PAGO = "PAGO"
    ENVIADO = "ENVIADO"
    CANCELADO = "CANCELADO"


class StatusPagamento(str, Enum):
    PENDENTE = "PENDENTE"
    APROVADO = "APROVADO"
    EXPIRADO = "EXPIRADO"
    CANCELADO = "CANCELADO"
    ESTORNADO = "ESTORNADO"


class TipoPagamento(str, Enum):
    CARTAO_CREDITO = "CARTAO_CREDITO"
    PIX = "PIX"
    BOLETO = "BOLETO"


class TipoChavePix(str, Enum):
    CPF = "CPF"
    EMAIL = "EMAIL"
    TELEFONE = "TELEFONE"
    ALEATORIA = "ALEATORIA"


TRANSICOES_VALIDAS: dict[EstadoPedido, frozenset[EstadoPedido]] = {
    EstadoPedido.CRIADO: frozenset({EstadoPedido.PAGO, EstadoPedido.CANCELADO}),
    EstadoPedido.PAGO: frozenset({EstadoPedido.ENVIADO, EstadoPedido.CANCELADO}),
    EstadoPedido.ENVIADO: frozenset(),
    EstadoPedido.CANCELADO: frozenset(),
}


def _agora_utc() -> datetime:
    return datetime.now(timezone.utc)


def _garantir_datetime(valor: Optional[date | datetime]) -> datetime:
    if valor is None:
        return _agora_utc()
    if isinstance(valor, datetime):
        if valor.tzinfo is None:
            return valor.replace(tzinfo=timezone.utc)
        return valor
    return datetime(valor.year, valor.month, valor.day, tzinfo=timezone.utc)


def _normalizar_decimal(
    valor: Decimal | int | str | float,
    nome_campo: str,
    *,
    permitir_zero: bool = False,
) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoDominioError(f"'{nome_campo}' não pode ser booleano.")
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise ValidacaoDominioError(f"Valor numérico inválido para '{nome_campo}'.") from exc

    if not dec.is_finite():
        raise ValidacaoDominioError(f"'{nome_campo}' deve ser um número finito.")
    if permitir_zero and dec < Decimal("0"):
        raise ValidacaoDominioError(f"'{nome_campo}' não pode ser negativo.")
    if not permitir_zero and dec <= Decimal("0"):
        raise ValidacaoDominioError(f"'{nome_campo}' deve ser maior que zero.")
    return dec


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _validar_texto_nao_vazio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoDominioError(f"'{nome_campo}' deve ser uma string não vazia.")
    return valor.strip()


def _validar_luhn(numero_limpo: str) -> bool:
    soma = 0
    alternar = False
    for char in reversed(numero_limpo):
        digito = ord(char) - ord("0")
        if alternar:
            digito *= 2
            if digito > 9:
                digito -= 9
        soma += digito
        alternar = not alternar
    return soma % 10 == 0


def _validar_cpf(cpf: str) -> bool:
    if not re.fullmatch(r"(?:\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})", cpf):
        return False
    digitos = re.sub(r"\D", "", cpf)
    if len(digitos) != 11 or len(set(digitos)) == 1:
        return False
    for peso_inicial in (10, 11):
        limite = peso_inicial - 1
        soma = sum(int(digitos[i]) * (peso_inicial - i) for i in range(limite))
        dv = (soma * 10) % 11
        if dv == 10:
            dv = 0
        if dv != int(digitos[limite]):
            return False
    return True


def _modulo_10(bloco: str) -> str:
    soma = 0
    multiplicador = 2
    for ch in reversed(bloco):
        produto = int(ch) * multiplicador
        if produto >= 10:
            produto = (produto // 10) + (produto % 10)
        soma += produto
        multiplicador = 1 if multiplicador == 2 else 2
    resto = soma % 10
    return "0" if resto == 0 else str(10 - resto)


def _modulo_11_boleto(bloco: str) -> str:
    soma = 0
    peso = 2
    for ch in reversed(bloco):
        soma += int(ch) * peso
        peso = 2 if peso == 9 else peso + 1
    dv = 11 - (soma % 11)
    if dv in (0, 10, 11):
        return "1"
    return str(dv)


def _gerar_codigos_boleto(
    valor_final: Decimal,
    data_vencimento: date,
    codigo_banco: str = "341",
) -> tuple[str, str]:
    valor_centavos = int((_arredondar_moeda(valor_final) * 100).to_integral_value())
    if valor_centavos <= 0 or valor_centavos > 9_999_999_999:
        raise DadosBoletoInvalidoError(
            "Valor do boleto fora dos limites representáveis no código de barras."
        )

    data_base_pos_2025 = date(2025, 2, 22)
    data_base_original = date(1997, 10, 7)
    if data_vencimento >= data_base_pos_2025:
        fator = 1000 + ((data_vencimento - data_base_pos_2025).days % 9000)
    else:
        dias = max(0, (data_vencimento - data_base_original).days)
        fator = dias % 10000

    moeda = "9"
    fator_str = f"{fator:04d}"
    valor_str = f"{valor_centavos:010d}"
    campo_livre = f"{uuid.uuid4().int % (10**25):025d}"

    sem_dv = f"{codigo_banco}{moeda}{fator_str}{valor_str}{campo_livre}"
    dv_geral = _modulo_11_boleto(sem_dv)
    codigo_barras = f"{codigo_banco}{moeda}{dv_geral}{fator_str}{valor_str}{campo_livre}"

    c1_base = f"{codigo_banco}{moeda}{campo_livre[:5]}"
    c1 = f"{c1_base}{_modulo_10(c1_base)}"

    c2_base = campo_livre[5:15]
    c2 = f"{c2_base}{_modulo_10(c2_base)}"

    c3_base = campo_livre[15:25]
    c3 = f"{c3_base}{_modulo_10(c3_base)}"

    linha_digitavel = (
        f"{c1[:5]}.{c1[5:]} "
        f"{c2[:5]}.{c2[5:]} "
        f"{c3[:5]}.{c3[5:]} "
        f"{dv_geral} "
        f"{fator_str}{valor_str}"
    )
    return codigo_barras, linha_digitavel


# =============================================================================
# Entidades do Pedido
# =============================================================================


@dataclass(frozen=True)
class Cliente:
    cliente_id: str
    nome: str
    email: str
    documento: Optional[str] = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "cliente_id", _validar_texto_nao_vazio(self.cliente_id, "cliente_id")
        )
        object.__setattr__(self, "nome", _validar_texto_nao_vazio(self.nome, "nome"))
        email_limpo = _validar_texto_nao_vazio(self.email, "email")
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email_limpo):
            raise ValidacaoDominioError("E-mail do cliente inválido.")
        object.__setattr__(self, "email", email_limpo)
        if self.documento is not None:
            object.__setattr__(
                self, "documento", _validar_texto_nao_vazio(self.documento, "documento")
            )


@dataclass(frozen=True)
class ItemPedido:
    produto: str
    quantidade: int
    preco_unitario: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "produto", _validar_texto_nao_vazio(self.produto, "produto"))
        if isinstance(self.quantidade, bool) or not isinstance(self.quantidade, int):
            raise ValidacaoDominioError("'quantidade' deve ser um número inteiro.")
        if self.quantidade <= 0:
            raise ValidacaoDominioError("'quantidade' deve ser maior que zero.")
        preco = _arredondar_moeda(
            _normalizar_decimal(self.preco_unitario, "preco_unitario")
        )
        object.__setattr__(self, "preco_unitario", preco)

    @property
    def subtotal(self) -> Decimal:
        return _arredondar_moeda(self.preco_unitario * Decimal(self.quantidade))


@dataclass(frozen=True)
class RegistroTransicao:
    estado_anterior: Optional[EstadoPedido]
    novo_estado: EstadoPedido
    data_hora: datetime
    observacao: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "estado_anterior": self.estado_anterior.value if self.estado_anterior else None,
            "novo_estado": self.novo_estado.value,
            "data_hora": self.data_hora.isoformat(),
            "observacao": self.observacao,
        }


# =============================================================================
# Pagamento e Políticas / Métodos
# =============================================================================


@dataclass
class Pagamento:
    pagamento_id: str
    tipo: TipoPagamento
    valor_original: Decimal
    desconto: Decimal
    acrescimo_juros: Decimal
    valor_final: Decimal
    status: StatusPagamento
    criado_em: datetime
    detalhes: dict[str, Any] = field(default_factory=dict)
    codigo_transacao: Optional[str] = None
    confirmado_em: Optional[datetime] = None
    codigo_estorno: Optional[str] = None
    estornado_em: Optional[datetime] = None
    motivo_estorno: Optional[str] = None

    def confirmar(self, codigo_transacao: str, data_confirmacao: datetime) -> None:
        if self.status != StatusPagamento.PENDENTE:
            raise OperacaoPagamentoInvalidaError(
                f"Apenas pagamentos pendentes podem ser confirmados (status atual: '{self.status.value}')."
            )
        codigo = _validar_texto_nao_vazio(codigo_transacao, "codigo_transacao")
        self.codigo_transacao = codigo
        self.confirmado_em = data_confirmacao
        self.status = StatusPagamento.APROVADO

    def marcar_expirado(self) -> None:
        if self.status != StatusPagamento.PENDENTE:
            raise OperacaoPagamentoInvalidaError(
                "Apenas pagamentos pendentes podem expirar."
            )
        self.status = StatusPagamento.EXPIRADO

    def cancelar_pendente(self) -> None:
        if self.status != StatusPagamento.PENDENTE:
            raise OperacaoPagamentoInvalidaError(
                "Apenas pagamentos pendentes podem ser cancelados diretamente."
            )
        self.status = StatusPagamento.CANCELADO

    def estornar(self, motivo: str, data_estorno: datetime) -> str:
        if self.status != StatusPagamento.APROVADO:
            raise EstornoError(
                f"Apenas pagamentos aprovados podem ser estornados (status atual: '{self.status.value}')."
            )
        motivo_limpo = _validar_texto_nao_vazio(motivo, "motivo")
        codigo = f"EST-{uuid.uuid4().hex[:12].upper()}"
        self.codigo_estorno = codigo
        self.estornado_em = data_estorno
        self.motivo_estorno = motivo_limpo
        self.status = StatusPagamento.ESTORNADO
        return codigo

    def to_dict(self) -> dict[str, Any]:
        return {
            "pagamento_id": self.pagamento_id,
            "tipo": self.tipo.value,
            "status": self.status.value,
            "valor_original": str(self.valor_original),
            "desconto": str(self.desconto),
            "acrescimo_juros": str(self.acrescimo_juros),
            "valor_final": str(self.valor_final),
            "codigo_transacao": self.codigo_transacao,
            "criado_em": self.criado_em.isoformat(),
            "confirmado_em": self.confirmado_em.isoformat() if self.confirmado_em else None,
            "codigo_estorno": self.codigo_estorno,
            "estornado_em": self.estornado_em.isoformat() if self.estornado_em else None,
            "motivo_estorno": self.motivo_estorno,
            "detalhes": dict(self.detalhes),
        }


class MetodoPagamento(ABC):
    """Interface abstrata para estratégias de processamento de pagamento."""

    @property
    @abstractmethod
    def tipo(self) -> TipoPagamento:
        """Retorna o tipo do método de pagamento."""

    @abstractmethod
    def processar(self, valor_base: Decimal, referencia: datetime) -> Pagamento:
        """Valida regras do método e constrói a entidade Pagamento resultante."""


@dataclass(frozen=True)
class PoliticaCartao:
    max_parcelas: int = 12
    parcelas_sem_juros: int = 3
    taxa_juros_mensal: Decimal = Decimal("0.0199")
    valor_minimo_parcela: Decimal = Decimal("10.00")

    def __post_init__(self) -> None:
        if self.max_parcelas < 1:
            raise ValidacaoDominioError("'max_parcelas' deve ser >= 1.")
        if self.parcelas_sem_juros < 1 or self.parcelas_sem_juros > self.max_parcelas:
            raise ValidacaoDominioError(
                "'parcelas_sem_juros' deve estar entre 1 e 'max_parcelas'."
            )
        taxa = _normalizar_decimal(
            self.taxa_juros_mensal, "taxa_juros_mensal", permitir_zero=True
        )
        minimo = _arredondar_moeda(
            _normalizar_decimal(self.valor_minimo_parcela, "valor_minimo_parcela")
        )
        object.__setattr__(self, "taxa_juros_mensal", taxa)
        object.__setattr__(self, "valor_minimo_parcela", minimo)


@dataclass(frozen=True)
class MetodoCartaoCredito(MetodoPagamento):
    titular: str
    numero_cartao: str = field(repr=False)
    validade: str
    cvv: str = field(repr=False)
    parcelas: int = 1
    politica: PoliticaCartao = field(default_factory=PoliticaCartao)

    def __post_init__(self) -> None:
        object.__setattr__(self, "titular", _validar_texto_nao_vazio(self.titular, "titular"))
        if not isinstance(self.numero_cartao, str):
            raise DadosCartaoInvalidoError("Número do cartão deve ser uma string.")
        numero_limpo = re.sub(r"[\s-]+", "", self.numero_cartao)
        if (
            not numero_limpo.isdigit()
            or not (13 <= len(numero_limpo) <= 19)
            or len(set(numero_limpo)) == 1
            or not _validar_luhn(numero_limpo)
        ):
            raise DadosCartaoInvalidoError("Número de cartão de crédito inválido (falha no Luhn).")
        object.__setattr__(self, "numero_cartao", numero_limpo)

        if not isinstance(self.validade, str):
            raise DadosCartaoInvalidoError("Data de validade deve ser informada como texto.")
        match_val = re.fullmatch(r"\s*(\d{2})/(\d{2}|\d{4})\s*", self.validade)
        if not match_val:
            raise DadosCartaoInvalidoError(
                "Formato de validade inválido. Utilize 'MM/AA' ou 'MM/AAAA'."
            )
        mes = int(match_val.group(1))
        if not (1 <= mes <= 12):
            raise DadosCartaoInvalidoError("Mês de validade do cartão inválido.")
        ano_str = match_val.group(2)
        ano = 2000 + int(ano_str) if len(ano_str) == 2 else int(ano_str)
        object.__setattr__(self, "validade", f"{mes:02d}/{ano:04d}")

        if not isinstance(self.cvv, str) or not re.fullmatch(r"\d{3,4}", self.cvv.strip()):
            raise DadosCartaoInvalidoError("CVV deve conter 3 ou 4 dígitos numéricos.")
        object.__setattr__(self, "cvv", self.cvv.strip())

        if isinstance(self.parcelas, bool) or not isinstance(self.parcelas, int):
            raise ParcelamentoInvalidoError("Número de parcelas deve ser inteiro.")
        if not (1 <= self.parcelas <= self.politica.max_parcelas):
            raise ParcelamentoInvalidoError(
                f"Número de parcelas permitido: entre 1 e {self.politica.max_parcelas}."
            )

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.CARTAO_CREDITO

    def _validar_expiracao(self, referencia: date) -> None:
        mes_str, ano_str = self.validade.split("/")
        mes, ano = int(mes_str), int(ano_str)
        if (ano, mes) < (referencia.year, referencia.month):
            raise CartaoExpiradoError(
                f"Cartão expirado em {self.validade}."
            )

    def _calcular_valores(self, valor_base: Decimal) -> tuple[Decimal, Decimal, Decimal]:
        if self.parcelas <= self.politica.parcelas_sem_juros:
            valor_final = valor_base
            juros = Decimal("0.00")
        else:
            fator = (Decimal("1") + self.politica.taxa_juros_mensal) ** self.parcelas
            valor_final = _arredondar_moeda(valor_base * fator)
            juros = valor_final - valor_base

        valor_parcela = _arredondar_moeda(valor_final / Decimal(self.parcelas))
        if valor_parcela < self.politica.valor_minimo_parcela:
            raise ParcelamentoInvalidoError(
                f"Valor da parcela (R$ {valor_parcela}) é inferior ao mínimo permitido "
                f"(R$ {self.politica.valor_minimo_parcela})."
            )
        return valor_final, juros, valor_parcela

    def processar(self, valor_base: Decimal, referencia: datetime) -> Pagamento:
        self._validar_expiracao(referencia.date())
        valor_final, juros, valor_parcela = self._calcular_valores(valor_base)
        mascara = f"**** **** **** {self.numero_cartao[-4:]}"
        codigo_transacao = f"CC-{uuid.uuid4().hex[:12].upper()}"

        return Pagamento(
            pagamento_id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            tipo=self.tipo,
            valor_original=valor_base,
            desconto=Decimal("0.00"),
            acrescimo_juros=juros,
            valor_final=valor_final,
            status=StatusPagamento.APROVADO,
            criado_em=referencia,
            codigo_transacao=codigo_transacao,
            confirmado_em=referencia,
            detalhes={
                "titular": self.titular,
                "cartao_mascarado": mascara,
                "validade": self.validade,
                "parcelas": self.parcelas,
                "valor_parcela": str(valor_parcela),
                "com_juros": juros > Decimal("0.00"),
                "taxa_juros_mensal": str(self.politica.taxa_juros_mensal)
                if juros > Decimal("0.00")
                else "0.00",
            },
        )


@dataclass(frozen=True)
class PoliticaPix:
    percentual_desconto: Decimal = Decimal("0.05")

    def __post_init__(self) -> None:
        desc = _normalizar_decimal(
            self.percentual_desconto, "percentual_desconto", permitir_zero=True
        )
        if desc >= Decimal("1"):
            raise ValidacaoDominioError("'percentual_desconto' deve ser menor que 1 (100%).")
        object.__setattr__(self, "percentual_desconto", desc)


@dataclass(frozen=True)
class MetodoPix(MetodoPagamento):
    chave_pix: str
    tipo_chave: Optional[TipoChavePix] = None
    politica: PoliticaPix = field(default_factory=PoliticaPix)

    def __post_init__(self) -> None:
        chave = _validar_texto_nao_vazio(self.chave_pix, "chave_pix")
        tipo_detectado = self._validar_e_detectar_chave(chave, self.tipo_chave)
        object.__setattr__(self, "chave_pix", chave)
        object.__setattr__(self, "tipo_chave", tipo_detectado)

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.PIX

    @staticmethod
    def _eh_uuid(valor: str) -> bool:
        return bool(
            re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                valor,
            )
        )

    @staticmethod
    def _eh_email(valor: str) -> bool:
        if len(valor) > 77 or ".." in valor:
            return False
        return bool(
            re.fullmatch(
                r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+",
                valor,
            )
        )

    @staticmethod
    def _eh_telefone(valor: str) -> bool:
        return bool(
            re.fullmatch(r"\+[1-9]\d{9,14}", valor)
            or re.fullmatch(r"\(\d{2}\)\s?(?:9\d{4}|\d{4})-\d{4}", valor)
        )

    @classmethod
    def _validar_e_detectar_chave(
        cls, chave: str, tipo_informado: Optional[TipoChavePix]
    ) -> TipoChavePix:
        validadores = {
            TipoChavePix.CPF: _validar_cpf,
            TipoChavePix.EMAIL: cls._eh_email,
            TipoChavePix.TELEFONE: cls._eh_telefone,
            TipoChavePix.ALEATORIA: cls._eh_uuid,
        }
        if tipo_informado is not None:
            if not validadores[tipo_informado](chave):
                raise ChavePixInvalidaError(
                    f"Chave Pix inválida para o tipo '{tipo_informado.value}'."
                )
            return tipo_informado

        if re.fullmatch(r"(?:\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2})", chave):
            if not _validar_cpf(chave):
                raise ChavePixInvalidaError("Chave Pix de CPF com dígitos verificadores inválidos.")
            return TipoChavePix.CPF

        for tipo_chave in (TipoChavePix.ALEATORIA, TipoChavePix.TELEFONE, TipoChavePix.EMAIL):
            if validadores[tipo_chave](chave):
                return tipo_chave

        raise ChavePixInvalidaError(
            "Formato de chave Pix inválido. Aceito: CPF, e-mail, telefone ou chave aleatória (UUID)."
        )

    def processar(self, valor_base: Decimal, referencia: datetime) -> Pagamento:
        desconto = _arredondar_moeda(valor_base * self.politica.percentual_desconto)
        valor_final = valor_base - desconto
        if valor_final <= Decimal("0.00"):
            raise PagamentoError("Valor final após desconto deve permanecer positivo.")

        codigo_transacao = f"PIX-{uuid.uuid4().hex[:16].upper()}"
        return Pagamento(
            pagamento_id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            tipo=self.tipo,
            valor_original=valor_base,
            desconto=desconto,
            acrescimo_juros=Decimal("0.00"),
            valor_final=valor_final,
            status=StatusPagamento.APROVADO,
            criado_em=referencia,
            codigo_transacao=codigo_transacao,
            confirmado_em=referencia,
            detalhes={
                "chave_pix": self.chave_pix,
                "tipo_chave": self.tipo_chave.value if self.tipo_chave else None,
                "percentual_desconto": str(self.politica.percentual_desconto),
            },
        )


@dataclass(frozen=True)
class PoliticaBoleto:
    prazo_vencimento_dias: int = 3
    codigo_banco: str = "341"

    def __post_init__(self) -> None:
        if isinstance(self.prazo_vencimento_dias, bool) or self.prazo_vencimento_dias < 0:
            raise DadosBoletoInvalidoError("'prazo_vencimento_dias' deve ser inteiro >= 0.")
        if not re.fullmatch(r"\d{3}", self.codigo_banco):
            raise DadosBoletoInvalidoError("'codigo_banco' deve conter exatamente 3 dígitos.")


@dataclass(frozen=True)
class MetodoBoleto(MetodoPagamento):
    data_vencimento: Optional[date] = None
    politica: PoliticaBoleto = field(default_factory=PoliticaBoleto)

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.BOLETO

    def processar(self, valor_base: Decimal, referencia: datetime) -> Pagamento:
        data_emissao = referencia.date()
        vencimento = (
            self.data_vencimento
            if self.data_vencimento is not None
            else data_emissao + timedelta(days=self.politica.prazo_vencimento_dias)
        )
        if vencimento < data_emissao:
            raise DadosBoletoInvalidoError(
                "A data de vencimento do boleto não pode ser anterior à data de emissão."
            )

        codigo_barras, linha_digitavel = _gerar_codigos_boleto(
            valor_base, vencimento, self.politica.codigo_banco
        )

        return Pagamento(
            pagamento_id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            tipo=self.tipo,
            valor_original=valor_base,
            desconto=Decimal("0.00"),
            acrescimo_juros=Decimal("0.00"),
            valor_final=valor_base,
            status=StatusPagamento.PENDENTE,
            criado_em=referencia,
            detalhes={
                "codigo_barras": codigo_barras,
                "linha_digitavel": linha_digitavel,
                "data_emissao": data_emissao.isoformat(),
                "data_vencimento": vencimento.isoformat(),
                "codigo_banco": self.politica.codigo_banco,
            },
        )


# =============================================================================
# Agregado Pedido e Máquina de Estados
# =============================================================================


class Pedido:
    """Representa um pedido com máquina de estados estrita e histórico imutável."""

    def __init__(
        self,
        pedido_id: str,
        cliente: Cliente,
        itens: list[ItemPedido] | tuple[ItemPedido, ...],
        criado_em: Optional[datetime] = None,
        observacao_inicial: str = "Pedido criado",
    ) -> None:
        self._pedido_id = _validar_texto_nao_vazio(pedido_id, "pedido_id")
        if not isinstance(cliente, Cliente):
            raise ValidacaoDominioError("'cliente' deve ser uma instância de Cliente.")
        itens_tuple = tuple(itens)
        if not itens_tuple:
            raise ValidacaoDominioError("O pedido deve conter ao menos um item.")
        for item in itens_tuple:
            if not isinstance(item, ItemPedido):
                raise ValidacaoDominioError("Todos os itens devem ser instâncias de ItemPedido.")

        self._cliente = cliente
        self._itens: tuple[ItemPedido, ...] = itens_tuple
        self._valor_itens = _arredondar_moeda(
            sum((item.subtotal for item in itens_tuple), Decimal("0.00"))
        )
        self._criado_em = _garantir_datetime(criado_em)
        self._estado = EstadoPedido.CRIADO
        self._pagamento: Optional[Pagamento] = None
        self._codigo_rastreamento: Optional[str] = None
        self._historico: list[RegistroTransicao] = [
            RegistroTransicao(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                data_hora=self._criado_em,
                observacao=_validar_texto_nao_vazio(observacao_inicial, "observacao_inicial"),
            )
        ]

    @property
    def pedido_id(self) -> str:
        return self._pedido_id

    @property
    def cliente(self) -> Cliente:
        return self._cliente

    @property
    def itens(self) -> tuple[ItemPedido, ...]:
        return self._itens

    @property
    def valor_itens(self) -> Decimal:
        return self._valor_itens

    @property
    def valor_total(self) -> Decimal:
        if self._pagamento and self._pagamento.status in {
            StatusPagamento.PENDENTE,
            StatusPagamento.APROVADO,
            StatusPagamento.ESTORNADO,
        }:
            return self._pagamento.valor_final
        return self._valor_itens

    @property
    def criado_em(self) -> datetime:
        return self._criado_em

    @property
    def estado(self) -> EstadoPedido:
        return self._estado

    @property
    def historico(self) -> tuple[RegistroTransicao, ...]:
        return tuple(self._historico)

    @property
    def pagamento(self) -> Optional[Pagamento]:
        return self._pagamento

    @property
    def codigo_rastreamento(self) -> Optional[str]:
        return self._codigo_rastreamento

    def definir_pagamento(self, pagamento: Pagamento) -> None:
        if self._estado != EstadoPedido.CRIADO:
            raise OperacaoPagamentoInvalidaError(
                f"Não é possível associar pagamento a um pedido no estado '{self._estado.value}'."
            )
        self._pagamento = pagamento

    def definir_codigo_rastreamento(self, codigo_rastreamento: str) -> None:
        self._codigo_rastreamento = _validar_texto_nao_vazio(
            codigo_rastreamento, "codigo_rastreamento"
        )

    def transicionar_estado(
        self,
        novo_estado: EstadoPedido,
        observacao: str,
        data_hora: Optional[datetime] = None,
    ) -> RegistroTransicao:
        if novo_estado not in TRANSICOES_VALIDAS[self._estado]:
            raise TransicaoEstadoInvalidaError(self._estado, novo_estado)

        registro = RegistroTransicao(
            estado_anterior=self._estado,
            novo_estado=novo_estado,
            data_hora=_garantir_datetime(data_hora),
            observacao=_validar_texto_nao_vazio(observacao, "observacao"),
        )
        self._estado = novo_estado
        self._historico.append(registro)
        return registro

    def gerar_resumo(self) -> dict[str, Any]:
        desconto = self._pagamento.desconto if self._pagamento else Decimal("0.00")
        juros = self._pagamento.acrescimo_juros if self._pagamento else Decimal("0.00")
        return {
            "pedido_id": self._pedido_id,
            "criado_em": self._criado_em.isoformat(),
            "estado_atual": self._estado.value,
            "cliente": {
                "cliente_id": self._cliente.cliente_id,
                "nome": self._cliente.nome,
                "email": self._cliente.email,
                "documento": self._cliente.documento,
            },
            "itens": [
                {
                    "produto": item.produto,
                    "quantidade": item.quantidade,
                    "preco_unitario": str(item.preco_unitario),
                    "subtotal": str(item.subtotal),
                }
                for item in self._itens
            ],
            "valor_itens": str(self._valor_itens),
            "desconto": str(desconto),
            "acrescimo_juros": str(juros),
            "valor_total": str(self.valor_total),
            "codigo_rastreamento": self._codigo_rastreamento,
            "pagamento": self._pagamento.to_dict() if self._pagamento else None,
            "historico_transicoes": [reg.to_dict() for reg in self._historico],
        }


# =============================================================================
# Processador de Pedidos e Pagamentos
# =============================================================================


class ProcessadorPedidos:
    """Orquestra criação, pagamento, compensação, despacho, cancelamento e consulta."""

    def __init__(self) -> None:
        self._pedidos: dict[str, Pedido] = {}

    def _obter_pedido(self, pedido_id: str) -> Pedido:
        chave = _validar_texto_nao_vazio(pedido_id, "pedido_id")
        pedido = self._pedidos.get(chave)
        if pedido is None:
            raise PedidoNaoEncontradoError(f"Pedido '{chave}' não encontrado.")
        return pedido

    def criar_pedido(
        self,
        cliente: Cliente,
        itens: list[ItemPedido] | tuple[ItemPedido, ...],
        pedido_id: Optional[str] = None,
        criado_em: Optional[datetime] = None,
        observacao: str = "Pedido criado",
    ) -> Pedido:
        identificador = (
            _validar_texto_nao_vazio(pedido_id, "pedido_id")
            if pedido_id is not None
            else f"PED-{uuid.uuid4().hex[:8].upper()}"
        )
        if identificador in self._pedidos:
            raise PedidoDuplicadoError(f"Já existe um pedido com o ID '{identificador}'.")

        pedido = Pedido(
            pedido_id=identificador,
            cliente=cliente,
            itens=itens,
            criado_em=criado_em,
            observacao_inicial=observacao,
        )
        self._pedidos[identificador] = pedido
        return pedido

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo_pagamento: MetodoPagamento,
        data_referencia: Optional[date | datetime] = None,
    ) -> Pagamento:
        if not isinstance(metodo_pagamento, MetodoPagamento):
            raise ValidacaoDominioError(
                "'metodo_pagamento' deve ser uma instância de MetodoPagamento."
            )

        pedido = self._obter_pedido(pedido_id)
        if pedido.estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(pedido.estado, EstadoPedido.PAGO)

        referencia = _garantir_datetime(data_referencia)

        if pedido.pagamento and pedido.pagamento.status == StatusPagamento.PENDENTE:
            venc_iso = pedido.pagamento.detalhes.get("data_vencimento")
            if venc_iso and referencia.date() > date.fromisoformat(venc_iso):
                pedido.pagamento.marcar_expirado()
            else:
                raise PagamentoPendenteError(
                    "O pedido já possui um boleto pendente dentro do prazo de vencimento."
                )

        pagamento = metodo_pagamento.processar(pedido.valor_itens, referencia)
        pedido.definir_pagamento(pagamento)

        if pagamento.status == StatusPagamento.APROVADO:
            pedido.transicionar_estado(
                EstadoPedido.PAGO,
                observacao=(
                    f"Pagamento aprovado via {pagamento.tipo.value} "
                    f"(transação {pagamento.codigo_transacao})."
                ),
                data_hora=referencia,
            )

        return pagamento

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        codigo_transacao_bancaria: Optional[str] = None,
        data_compensacao: Optional[date | datetime] = None,
    ) -> Pagamento:
        pedido = self._obter_pedido(pedido_id)
        if pedido.estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(pedido.estado, EstadoPedido.PAGO)

        pagamento = pedido.pagamento
        if pagamento is None or pagamento.tipo != TipoPagamento.BOLETO:
            raise OperacaoPagamentoInvalidaError(
                "O pedido não possui um pagamento por boleto para compensação."
            )
        if pagamento.status != StatusPagamento.PENDENTE:
            raise OperacaoPagamentoInvalidaError(
                f"O boleto não está pendente para compensação (status: '{pagamento.status.value}')."
            )

        momento = _garantir_datetime(data_compensacao)
        data_vencimento = date.fromisoformat(pagamento.detalhes["data_vencimento"])
        if momento.date() > data_vencimento:
            pagamento.marcar_expirado()
            raise BoletoVencidoError(
                f"Boleto vencido em {data_vencimento.isoformat()}; "
                f"liquidação recusada na data {momento.date().isoformat()}."
            )

        codigo = (
            codigo_transacao_bancaria
            if codigo_transacao_bancaria is not None
            else f"BOL-{uuid.uuid4().hex[:12].upper()}"
        )
        pagamento.confirmar(codigo_transacao=codigo, data_confirmacao=momento)
        pedido.transicionar_estado(
            EstadoPedido.PAGO,
            observacao=f"Boleto compensado com sucesso (transação {pagamento.codigo_transacao}).",
            data_hora=momento,
        )
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        observacao: Optional[str] = None,
        data_referencia: Optional[date | datetime] = None,
    ) -> Pedido:
        pedido = self._obter_pedido(pedido_id)
        codigo = _validar_texto_nao_vazio(codigo_rastreamento, "codigo_rastreamento")
        momento = _garantir_datetime(data_referencia)

        if EstadoPedido.ENVIADO not in TRANSICOES_VALIDAS[pedido.estado]:
            raise TransicaoEstadoInvalidaError(pedido.estado, EstadoPedido.ENVIADO)

        pedido.definir_codigo_rastreamento(codigo)
        pedido.transicionar_estado(
            EstadoPedido.ENVIADO,
            observacao=observacao or f"Pedido despachado (rastreamento: {codigo}).",
            data_hora=momento,
        )
        return pedido

    def cancelar_pedido(
        self,
        pedido_id: str,
        motivo: str = "Cancelamento solicitado pelo cliente",
        data_referencia: Optional[date | datetime] = None,
    ) -> Pedido:
        pedido = self._obter_pedido(pedido_id)
        motivo_limpo = _validar_texto_nao_vazio(motivo, "motivo")
        momento = _garantir_datetime(data_referencia)

        if EstadoPedido.CANCELADO not in TRANSICOES_VALIDAS[pedido.estado]:
            raise TransicaoEstadoInvalidaError(pedido.estado, EstadoPedido.CANCELADO)

        if pedido.estado == EstadoPedido.CRIADO:
            if pedido.pagamento and pedido.pagamento.status == StatusPagamento.PENDENTE:
                pedido.pagamento.cancelar_pendente()
            observacao = f"Pedido cancelado antes do pagamento. Motivo: {motivo_limpo}."
        else:
            if pedido.pagamento is None or pedido.pagamento.status != StatusPagamento.APROVADO:
                raise EstornoError(
                    "Pedido marcado como PAGO sem pagamento aprovado passível de estorno."
                )
            codigo_estorno = pedido.pagamento.estornar(motivo_limpo, momento)
            observacao = (
                f"Pedido cancelado com estorno de R$ {pedido.pagamento.valor_final} "
                f"(código {codigo_estorno}). Motivo: {motivo_limpo}."
            )

        pedido.transicionar_estado(
            EstadoPedido.CANCELADO,
            observacao=observacao,
            data_hora=momento,
        )
        return pedido

    def consultar_resumo(self, pedido_id: str) -> dict[str, Any]:
        pedido = self._obter_pedido(pedido_id)
        return pedido.gerar_resumo()


# =============================================================================
# Demonstração Executável
# =============================================================================


if __name__ == "__main__":
    import json

    processador = ProcessadorPedidos()
    cliente = Cliente(
        cliente_id="CLI-001",
        nome="Ana Silva",
        email="ana.silva@exemplo.com.br",
        documento="52998224725",
    )
    itens = [
        ItemPedido(produto="Teclado Mecânico", quantidade=1, preco_unitario=Decimal("350.00")),
        ItemPedido(produto="Mouse Sem Fio", quantidade=2, preco_unitario=Decimal("125.00")),
    ]

    # 1) Pix com desconto à vista e aprovação instantânea -> envio
    p1 = processador.criar_pedido(cliente, itens, pedido_id="PED-PIX-01")
    processador.processar_pagamento(p1.pedido_id, MetodoPix(chave_pix="52998224725"))
    processador.despachar_pedido(p1.pedido_id, codigo_rastreamento="BR123456789XY")
    assert p1.estado == EstadoPedido.ENVIADO

    # Tentar cancelar pedido enviado deve falhar
    try:
        processador.cancelar_pedido(p1.pedido_id, motivo="Desistência")
        raise AssertionError("Cancelamento de pedido enviado deveria falhar.")
    except TransicaoEstadoInvalidaError:
        pass

    # 2) Cartão de Crédito com parcelamento com juros e posterior estorno no cancelamento
    p2 = processador.criar_pedido(cliente, itens, pedido_id="PED-CC-02")
    processador.processar_pagamento(
        p2.pedido_id,
        MetodoCartaoCredito(
            titular="ANA SILVA",
            numero_cartao="4532 0151 1283 0366",
            validade="12/2028",
            cvv="123",
            parcelas=6,
        ),
    )
    processador.cancelar_pedido(p2.pedido_id, motivo="Produto fora de estoque")
    assert p2.estado == EstadoPedido.CANCELADO
    assert p2.pagamento is not None and p2.pagamento.status == StatusPagamento.ESTORNADO

    # 3) Boleto pendente, tentativa de envio bloqueada, compensação e despacho
    p3 = processador.criar_pedido(cliente, itens, pedido_id="PED-BOL-03")
    hoje = datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc)
    pag_boleto = processador.processar_pagamento(
        p3.pedido_id, MetodoBoleto(), data_referencia=hoje
    )
    assert p3.estado == EstadoPedido.CRIADO
    assert pag_boleto.status == StatusPagamento.PENDENTE

    try:
        processador.despachar_pedido(p3.pedido_id, codigo_rastreamento="BR000")
        raise AssertionError("Despacho antes da compensação deveria falhar.")
    except TransicaoEstadoInvalidaError:
        pass

    processador.confirmar_compensacao_boleto(
        p3.pedido_id, data_compensacao=datetime(2026, 12, 4, 15, 30, tzinfo=timezone.utc)
    )
    processador.despachar_pedido(p3.pedido_id, codigo_rastreamento="BR987654321XY")
    assert p3.estado == EstadoPedido.ENVIADO

    print(json.dumps(processador.consultar_resumo("PED-CC-02"), indent=2, ensure_ascii=False))
