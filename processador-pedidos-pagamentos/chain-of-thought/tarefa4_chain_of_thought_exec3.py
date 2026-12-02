from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import re
import secrets
from typing import Any, Sequence
import uuid


# =============================================================================
# Exceções de Domínio
# =============================================================================


class ProcessadorPedidosError(Exception):
    """Exceção base para erros do processador de pedidos e pagamentos."""


class DadosInvalidosError(ProcessadorPedidosError):
    """Lançada quando os dados de entrada violam regras estruturais ou de domínio."""


class PedidoNaoEncontradoError(ProcessadorPedidosError):
    """Lançada quando o pedido solicitado não está registrado."""


class PedidoDuplicadoError(ProcessadorPedidosError):
    """Lançada ao tentar registrar um pedido com identificador já existente."""


class TransicaoEstadoInvalidaError(ProcessadorPedidosError):
    """Lançada quando uma transição não é permitida pela máquina de estados."""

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


class PagamentoError(ProcessadorPedidosError):
    """Exceção base para falhas relacionadas ao processamento de pagamentos."""


class PagamentoInvalidoError(PagamentoError):
    """Lançada quando dados ou parâmetros do método de pagamento são inválidos."""


class BoletoVencidoError(PagamentoError):
    """Lançada quando se tenta liquidar um boleto após a data de vencimento."""

    def __init__(self, data_vencimento: date, data_compensacao: date) -> None:
        self.data_vencimento = data_vencimento
        self.data_compensacao = data_compensacao
        super().__init__(
            f"Boleto vencido em {data_vencimento.isoformat()}; "
            f"liquidação tentada em {data_compensacao.isoformat()}."
        )


class PagamentoPendenteExistenteError(PagamentoError):
    """Lançada quando já existe pagamento pendente ativo para o pedido."""


# =============================================================================
# Enumerações
# =============================================================================


class EstadoPedido(str, Enum):
    CRIADO = "CRIADO"
    PAGO = "PAGO"
    ENVIADO = "ENVIADO"
    CANCELADO = "CANCELADO"


class TipoMetodoPagamento(str, Enum):
    CARTAO_CREDITO = "CARTAO_CREDITO"
    PIX = "PIX"
    BOLETO = "BOLETO"


class StatusPagamento(str, Enum):
    PENDENTE = "PENDENTE"
    CONFIRMADO = "CONFIRMADO"
    VENCIDO = "VENCIDO"
    CANCELADO = "CANCELADO"
    ESTORNADO = "ESTORNADO"


class TipoChavePix(str, Enum):
    CPF = "CPF"
    EMAIL = "EMAIL"
    TELEFONE = "TELEFONE"
    CHAVE_ALEATORIA = "CHAVE_ALEATORIA"


# =============================================================================
# Funções Auxiliares de Validação e Normalização
# =============================================================================


_CENTAVOS = Decimal("0.01")


def _validar_texto_nao_vazio(valor: Any, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise DadosInvalidosError(f"O campo '{campo}' deve ser uma string não vazia.")
    return valor.strip()


def _normalizar_decimal(
    valor: Decimal | int | float | str,
    campo: str,
    *,
    quantizacao: Decimal | None = _CENTAVOS,
    estritamente_positivo: bool = False,
    minimo: Decimal | None = None,
) -> Decimal:
    if isinstance(valor, bool):
        raise DadosInvalidosError(f"O campo '{campo}' não aceita valores booleanos.")

    if isinstance(valor, Decimal):
        numero = valor
    elif isinstance(valor, (int, float, str)):
        texto = str(valor).strip()
        if not texto:
            raise DadosInvalidosError(f"O campo '{campo}' não pode estar vazio.")
        try:
            numero = Decimal(texto)
        except InvalidOperation as exc:
            raise DadosInvalidosError(
                f"Valor numérico inválido para o campo '{campo}': {valor!r}."
            ) from exc
    else:
        raise DadosInvalidosError(
            f"Tipo inválido para o campo '{campo}': {type(valor).__name__}."
        )

    if not numero.is_finite():
        raise DadosInvalidosError(f"O campo '{campo}' deve ser um número finito.")

    if quantizacao is not None:
        numero = numero.quantize(quantizacao, rounding=ROUND_HALF_UP)

    if estritamente_positivo and numero <= Decimal("0"):
        raise DadosInvalidosError(f"O campo '{campo}' deve ser maior que zero.")

    if minimo is not None and numero < minimo:
        raise DadosInvalidosError(f"O campo '{campo}' não pode ser menor que {minimo}.")

    return numero


def _normalizar_datetime(momento: datetime | date | None) -> datetime:
    if momento is None:
        return datetime.now(timezone.utc)
    if isinstance(momento, datetime):
        if momento.tzinfo is None:
            return momento.replace(tzinfo=timezone.utc)
        return momento
    if isinstance(momento, date):
        return datetime(momento.year, momento.month, momento.day, tzinfo=timezone.utc)
    raise DadosInvalidosError(
        f"Data/hora inválida: esperado datetime ou date, recebido {type(momento).__name__}."
    )


def _normalizar_data(data_ref: datetime | date | None) -> date:
    if data_ref is None:
        return datetime.now(timezone.utc).date()
    if isinstance(data_ref, datetime):
        return data_ref.date()
    if isinstance(data_ref, date):
        return data_ref
    raise DadosInvalidosError(
        f"Data inválida: esperado date ou datetime, recebido {type(data_ref).__name__}."
    )


# =============================================================================
# Validadores e Geradores Específicos de Pagamento
# =============================================================================


class ValidadorCartao:
    """Validador de dados de cartão de crédito (Luhn, validade e CVV)."""

    _VALIDADE_REGEX = re.compile(r"^(0[1-9]|1[0-2])/(\d{2}|\d{4})$")
    _CVV_REGEX = re.compile(r"^\d{3,4}$")

    @classmethod
    def limpar_e_validar_numero(cls, numero: str) -> str:
        if not isinstance(numero, str) or not numero.strip():
            raise PagamentoInvalidoError("Número do cartão não informado.")
        if not re.fullmatch(r"[\d\s-]+", numero):
            raise PagamentoInvalidoError("Número do cartão contém caracteres inválidos.")

        digitos = re.sub(r"[\s-]+", "", numero)
        if not (13 <= len(digitos) <= 19) or set(digitos) == {"0"}:
            raise PagamentoInvalidoError(
                "Número do cartão deve conter entre 13 e 19 dígitos válidos."
            )
        if not cls.verificar_luhn(digitos):
            raise PagamentoInvalidoError("Número do cartão reprovado na verificação de Luhn.")
        return digitos

    @staticmethod
    def verificar_luhn(digitos: str) -> bool:
        if not digitos.isdigit():
            return False
        soma = 0
        for indice, caractere in enumerate(reversed(digitos)):
            valor = int(caractere)
            if indice % 2 == 1:
                valor *= 2
                if valor > 9:
                    valor -= 9
            soma += valor
        return soma % 10 == 0

    @staticmethod
    def mascarar_numero(digitos: str) -> str:
        return f"**** **** **** {digitos[-4:]}"

    @classmethod
    def validar_validade(cls, validade: str, data_referencia: date) -> str:
        if not isinstance(validade, str):
            raise PagamentoInvalidoError("Data de validade do cartão inválida.")
        correspondencia = cls._VALIDADE_REGEX.fullmatch(validade.strip())
        if not correspondencia:
            raise PagamentoInvalidoError(
                "Data de validade deve seguir o formato MM/AA ou MM/AAAA."
            )

        mes = int(correspondencia.group(1))
        ano_bruto = correspondencia.group(2)
        ano = 2000 + int(ano_bruto) if len(ano_bruto) == 2 else int(ano_bruto)

        if (ano, mes) < (data_referencia.year, data_referencia.month):
            raise PagamentoInvalidoError(f"Cartão expirado em {mes:02d}/{ano}.")
        return f"{mes:02d}/{ano}"

    @classmethod
    def validar_cvv(cls, cvv: str) -> str:
        if not isinstance(cvv, str) or not cls._CVV_REGEX.fullmatch(cvv.strip()):
            raise PagamentoInvalidoError("CVV deve conter exatamente 3 ou 4 dígitos numéricos.")
        return cvv.strip()


class ValidadorPix:
    """Validador de chaves Pix (CPF, e-mail, telefone ou chave aleatória)."""

    _EMAIL_REGEX = re.compile(
        r"^[a-zA-Z0-9.!#$%&'*+/=?^_`{|}~-]+"
        r"@[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
        r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+$"
    )
    _UUID_REGEX = re.compile(
        r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
    )
    _CPF_FORMATO_REGEX = re.compile(r"^(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})$")
    _TELEFONE_LOCAL_FORMATADO_REGEX = re.compile(
        r"^(?:\([1-9]\d\)\s?|[1-9]\d[\s-])(?:9\d{4}|\d{4})-?\d{4}$"
    )

    @classmethod
    def identificar_e_validar(
        cls,
        chave: str,
        tipo_esperado: TipoChavePix | None = None,
    ) -> tuple[TipoChavePix, str]:
        if not isinstance(chave, str) or not chave.strip():
            raise PagamentoInvalidoError("Chave Pix não informada.")

        limpa = chave.strip()
        if tipo_esperado is not None:
            validadores = {
                TipoChavePix.CPF: cls._validar_cpf,
                TipoChavePix.EMAIL: cls._validar_email,
                TipoChavePix.TELEFONE: cls._validar_telefone,
                TipoChavePix.CHAVE_ALEATORIA: cls._validar_chave_aleatoria,
            }
            return tipo_esperado, validadores[tipo_esperado](limpa)

        if "@" in limpa:
            return TipoChavePix.EMAIL, cls._validar_email(limpa)
        if cls._UUID_REGEX.fullmatch(limpa):
            return TipoChavePix.CHAVE_ALEATORIA, cls._validar_chave_aleatoria(limpa)
        if limpa.startswith("+") or cls._TELEFONE_LOCAL_FORMATADO_REGEX.fullmatch(limpa):
            return TipoChavePix.TELEFONE, cls._validar_telefone(limpa)
        if cls._CPF_FORMATO_REGEX.fullmatch(limpa):
            return TipoChavePix.CPF, cls._validar_cpf(limpa)

        raise PagamentoInvalidoError(
            "Chave Pix inválida. Informe um CPF, e-mail, telefone ou chave aleatória (UUID)."
        )

    @classmethod
    def _validar_cpf(cls, chave: str) -> str:
        if not cls._CPF_FORMATO_REGEX.fullmatch(chave):
            raise PagamentoInvalidoError("Formato de CPF inválido para chave Pix.")
        digitos = re.sub(r"\D", "", chave)
        if len(digitos) != 11 or len(set(digitos)) == 1:
            raise PagamentoInvalidoError("CPF inválido para chave Pix.")

        soma1 = sum(int(digitos[i]) * (10 - i) for i in range(9))
        dv1 = 11 - (soma1 % 11)
        if dv1 >= 10:
            dv1 = 0

        soma2 = sum(int(digitos[i]) * (11 - i) for i in range(10))
        dv2 = 11 - (soma2 % 11)
        if dv2 >= 10:
            dv2 = 0

        if int(digitos[9]) != dv1 or int(digitos[10]) != dv2:
            raise PagamentoInvalidoError("Dígitos verificadores de CPF inválidos.")
        return digitos

    @classmethod
    def _validar_email(cls, chave: str) -> str:
        if len(chave) > 254 or not cls._EMAIL_REGEX.fullmatch(chave):
            raise PagamentoInvalidoError("E-mail inválido para chave Pix.")
        parte_local, _ = chave.split("@", 1)
        if (
            len(parte_local) > 64
            or ".." in parte_local
            or parte_local.startswith(".")
            or parte_local.endswith(".")
        ):
            raise PagamentoInvalidoError("E-mail inválido para chave Pix.")
        return chave.lower()

    @classmethod
    def _validar_telefone(cls, chave: str) -> str:
        if not re.fullmatch(r"[\d+\s()-]+", chave):
            raise PagamentoInvalidoError("Telefone contém caracteres inválidos para chave Pix.")

        compactado = re.sub(r"[\s()-]", "", chave)
        if compactado.startswith("+"):
            if compactado.startswith("+55"):
                if not re.fullmatch(r"\+55[1-9]\d{9,10}", compactado):
                    raise PagamentoInvalidoError(
                        "Telefone brasileiro (+55) inválido para chave Pix."
                    )
            elif not re.fullmatch(r"\+[1-9]\d{7,14}", compactado):
                raise PagamentoInvalidoError("Telefone internacional inválido para chave Pix.")
            return compactado

        if re.fullmatch(r"[1-9]\d{9,10}", compactado):
            return f"+55{compactado}"

        raise PagamentoInvalidoError("Telefone inválido para chave Pix.")

    @classmethod
    def _validar_chave_aleatoria(cls, chave: str) -> str:
        if not cls._UUID_REGEX.fullmatch(chave):
            raise PagamentoInvalidoError("Chave aleatória Pix deve ser um UUID válido.")
        return chave.lower()


class GeradorBoleto:
    """Gerador de código de barras (44 dígitos) e linha digitável (47 dígitos) padrão FEBRABAN."""

    CODIGO_BANCO = "001"
    CODIGO_MOEDA = "9"
    DATA_BASE_ANTIGA = date(1997, 10, 7)
    DATA_BASE_NOVA = date(2025, 2, 22)

    @classmethod
    def gerar(cls, valor: Decimal, data_vencimento: date) -> tuple[str, str]:
        centavos = int((valor * Decimal("100")).to_integral_value(rounding=ROUND_HALF_UP))
        if centavos <= 0 or centavos > 9_999_999_999:
            raise PagamentoInvalidoError(
                "Valor fora dos limites permitidos para emissão de boleto."
            )

        fator = cls._calcular_fator_vencimento(data_vencimento)
        valor_str = f"{centavos:010d}"
        campo_livre = f"{secrets.randbelow(10**25):025d}"

        bloco_sem_dv = f"{cls.CODIGO_BANCO}{cls.CODIGO_MOEDA}{fator}{valor_str}{campo_livre}"
        dv_geral = cls._mod11_geral(bloco_sem_dv)
        codigo_barras = (
            f"{cls.CODIGO_BANCO}{cls.CODIGO_MOEDA}{dv_geral}{fator}{valor_str}{campo_livre}"
        )

        bloco1 = f"{cls.CODIGO_BANCO}{cls.CODIGO_MOEDA}{campo_livre[:5]}"
        campo1 = f"{bloco1[:5]}.{bloco1[5:]}{cls._mod10(bloco1)}"

        bloco2 = campo_livre[5:15]
        campo2 = f"{bloco2[:5]}.{bloco2[5:]}{cls._mod10(bloco2)}"

        bloco3 = campo_livre[15:25]
        campo3 = f"{bloco3[:5]}.{bloco3[5:]}{cls._mod10(bloco3)}"

        campo4 = dv_geral
        campo5 = f"{fator}{valor_str}"

        linha_digitavel = f"{campo1} {campo2} {campo3} {campo4} {campo5}"
        return codigo_barras, linha_digitavel

    @classmethod
    def _calcular_fator_vencimento(cls, data_vencimento: date) -> str:
        if data_vencimento >= cls.DATA_BASE_NOVA:
            fator = 1000 + (data_vencimento - cls.DATA_BASE_NOVA).days
        else:
            fator = (data_vencimento - cls.DATA_BASE_ANTIGA).days
        if fator < 0 or fator > 9999:
            fator = fator % 10000
        return f"{fator:04d}"

    @staticmethod
    def _mod10(bloco: str) -> str:
        soma = 0
        peso = 2
        for caractere in reversed(bloco):
            produto = int(caractere) * peso
            if produto >= 10:
                produto = (produto // 10) + (produto % 10)
            soma += produto
            peso = 1 if peso == 2 else 2
        dv = (10 - (soma % 10)) % 10
        return str(dv)

    @staticmethod
    def _mod11_geral(bloco_43: str) -> str:
        soma = 0
        peso = 2
        for caractere in reversed(bloco_43):
            soma += int(caractere) * peso
            peso = 2 if peso == 9 else peso + 1
        dv = 11 - (soma % 11)
        if dv in (0, 1, 10, 11):
            dv = 1
        return str(dv)


# =============================================================================
# Entidades e Objetos de Valor do Domínio
# =============================================================================


@dataclass(frozen=True)
class Cliente:
    id: str
    nome: str
    email: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _validar_texto_nao_vazio(self.id, "cliente.id"))
        object.__setattr__(self, "nome", _validar_texto_nao_vazio(self.nome, "cliente.nome"))
        if self.email is not None:
            email_validado = ValidadorPix._validar_email(_validar_texto_nao_vazio(self.email, "email"))
            object.__setattr__(self, "email", email_validado)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "nome": self.nome,
            "email": self.email,
        }


@dataclass(frozen=True)
class ItemPedido:
    produto: str
    quantidade: int
    preco_unitario: Decimal | int | float | str

    def __post_init__(self) -> None:
        object.__setattr__(self, "produto", _validar_texto_nao_vazio(self.produto, "produto"))
        if isinstance(self.quantidade, bool) or not isinstance(self.quantidade, int):
            raise DadosInvalidosError("A quantidade do item deve ser um número inteiro.")
        if self.quantidade <= 0:
            raise DadosInvalidosError("A quantidade do item deve ser maior que zero.")
        preco = _normalizar_decimal(
            self.preco_unitario,
            "preco_unitario",
            quantizacao=_CENTAVOS,
            estritamente_positivo=True,
        )
        object.__setattr__(self, "preco_unitario", preco)

    @property
    def subtotal(self) -> Decimal:
        return (Decimal(self.quantidade) * self.preco_unitario).quantize(
            _CENTAVOS, rounding=ROUND_HALF_UP
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "produto": self.produto,
            "quantidade": self.quantidade,
            "preco_unitario": f"{self.preco_unitario:.2f}",
            "subtotal": f"{self.subtotal:.2f}",
        }


@dataclass(frozen=True)
class RegistroTransicao:
    estado_anterior: EstadoPedido | None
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


@dataclass
class RegistroPagamento:
    id_pagamento: str
    metodo: TipoMetodoPagamento
    status: StatusPagamento
    valor_base: Decimal
    desconto: Decimal
    juros: Decimal
    valor_final: Decimal
    criado_em: datetime
    codigo_transacao: str | None = None
    data_confirmacao: datetime | None = None
    data_vencimento: date | None = None
    codigo_barras: str | None = None
    linha_digitavel: str | None = None
    detalhes: dict[str, Any] = field(default_factory=dict)

    def confirmar(self, codigo_transacao: str, data_confirmacao: datetime) -> None:
        self.status = StatusPagamento.CONFIRMADO
        self.codigo_transacao = _validar_texto_nao_vazio(codigo_transacao, "codigo_transacao")
        self.data_confirmacao = _normalizar_datetime(data_confirmacao)

    def marcar_vencido(self) -> None:
        self.status = StatusPagamento.VENCIDO

    def cancelar(self) -> None:
        self.status = StatusPagamento.CANCELADO

    def estornar(self) -> None:
        self.status = StatusPagamento.ESTORNADO

    def esta_vencido(self, data_referencia: date) -> bool:
        return self.data_vencimento is not None and data_referencia > self.data_vencimento

    def to_dict(self) -> dict[str, Any]:
        return {
            "id_pagamento": self.id_pagamento,
            "metodo": self.metodo.value,
            "status": self.status.value,
            "valor_base": f"{self.valor_base:.2f}",
            "desconto": f"{self.desconto:.2f}",
            "juros": f"{self.juros:.2f}",
            "valor_final": f"{self.valor_final:.2f}",
            "criado_em": self.criado_em.isoformat(),
            "codigo_transacao": self.codigo_transacao,
            "data_confirmacao": (
                self.data_confirmacao.isoformat() if self.data_confirmacao else None
            ),
            "data_vencimento": (
                self.data_vencimento.isoformat() if self.data_vencimento else None
            ),
            "codigo_barras": self.codigo_barras,
            "linha_digitavel": self.linha_digitavel,
            "detalhes": dict(self.detalhes),
        }


@dataclass(frozen=True)
class RegistroEstorno:
    codigo_estorno: str
    codigo_transacao_original: str | None
    metodo: TipoMetodoPagamento
    valor_estornado: Decimal
    motivo: str
    data_estorno: datetime

    def to_dict(self) -> dict[str, Any]:
        return {
            "codigo_estorno": self.codigo_estorno,
            "codigo_transacao_original": self.codigo_transacao_original,
            "metodo": self.metodo.value,
            "valor_estornado": f"{self.valor_estornado:.2f}",
            "motivo": self.motivo,
            "data_estorno": self.data_estorno.isoformat(),
        }


# =============================================================================
# Métodos de Pagamento (Strategy Pattern)
# =============================================================================


class MetodoPagamento(ABC):
    """Interface abstrata para estratégias de pagamento."""

    @property
    @abstractmethod
    def tipo(self) -> TipoMetodoPagamento:
        """Retorna o tipo do método de pagamento."""

    @abstractmethod
    def processar(
        self,
        valor_base: Decimal,
        pedido_id: str,
        data_referencia: datetime | date | None = None,
    ) -> RegistroPagamento:
        """Valida os dados e executa a inicialização/confirmação do pagamento."""


@dataclass(frozen=True)
class PagamentoCartaoCredito(MetodoPagamento):
    numero_cartao: str = field(repr=False)
    titular: str
    validade: str
    cvv: str = field(repr=False)
    parcelas: int = 1
    max_parcelas: int = 12
    parcelas_sem_juros: int = 3
    taxa_juros_mensal: Decimal | int | float | str = Decimal("0.02")
    valor_minimo_parcela: Decimal | int | float | str = Decimal("10.00")

    def __post_init__(self) -> None:
        if isinstance(self.max_parcelas, bool) or not isinstance(self.max_parcelas, int):
            raise PagamentoInvalidoError("max_parcelas deve ser um inteiro.")
        if self.max_parcelas < 1:
            raise PagamentoInvalidoError("max_parcelas deve ser pelo menos 1.")
        if isinstance(self.parcelas_sem_juros, bool) or not isinstance(
            self.parcelas_sem_juros, int
        ):
            raise PagamentoInvalidoError("parcelas_sem_juros deve ser um inteiro.")
        if self.parcelas_sem_juros < 1:
            raise PagamentoInvalidoError("parcelas_sem_juros deve ser pelo menos 1.")

        taxa = _normalizar_decimal(
            self.taxa_juros_mensal,
            "taxa_juros_mensal",
            quantizacao=None,
            minimo=Decimal("0"),
        )
        minimo_parcela = _normalizar_decimal(
            self.valor_minimo_parcela,
            "valor_minimo_parcela",
            quantizacao=_CENTAVOS,
            estritamente_positivo=True,
        )
        object.__setattr__(self, "taxa_juros_mensal", taxa)
        object.__setattr__(self, "valor_minimo_parcela", minimo_parcela)

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.CARTAO_CREDITO

    def processar(
        self,
        valor_base: Decimal,
        pedido_id: str,
        data_referencia: datetime | date | None = None,
    ) -> RegistroPagamento:
        valor_normalizado = _normalizar_decimal(
            valor_base, "valor_base", quantizacao=_CENTAVOS, estritamente_positivo=True
        )
        momento = _normalizar_datetime(data_referencia)
        data_ref = momento.date()

        try:
            titular = _validar_texto_nao_vazio(self.titular, "titular")
        except DadosInvalidosError as exc:
            raise PagamentoInvalidoError("Nome do titular do cartão é obrigatório.") from exc

        if isinstance(self.parcelas, bool) or not isinstance(self.parcelas, int):
            raise PagamentoInvalidoError("O número de parcelas deve ser um número inteiro.")
        if not (1 <= self.parcelas <= self.max_parcelas):
            raise PagamentoInvalidoError(
                f"Número de parcelas deve estar entre 1 e {self.max_parcelas}."
            )

        digitos = ValidadorCartao.limpar_e_validar_numero(self.numero_cartao)
        validade_normalizada = ValidadorCartao.validar_validade(self.validade, data_ref)
        ValidadorCartao.validar_cvv(self.cvv)

        taxa_juros = self.taxa_juros_mensal
        assert isinstance(taxa_juros, Decimal)
        minimo_parcela = self.valor_minimo_parcela
        assert isinstance(minimo_parcela, Decimal)

        com_juros = self.parcelas > self.parcelas_sem_juros and taxa_juros > Decimal("0")
        if com_juros:
            fator = (Decimal("1") + taxa_juros) ** self.parcelas
            valor_final = (valor_normalizado * fator).quantize(
                _CENTAVOS, rounding=ROUND_HALF_UP
            )
            juros = (valor_final - valor_normalizado).quantize(
                _CENTAVOS, rounding=ROUND_HALF_UP
            )
        else:
            valor_final = valor_normalizado
            juros = Decimal("0.00")

        valor_parcela = (valor_final / Decimal(self.parcelas)).quantize(
            _CENTAVOS, rounding=ROUND_HALF_UP
        )
        if valor_parcela < minimo_parcela:
            raise PagamentoInvalidoError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo "
                f"permitido (R$ {minimo_parcela:.2f})."
            )

        return RegistroPagamento(
            id_pagamento=f"PAG-{uuid.uuid4().hex[:12].upper()}",
            metodo=self.tipo,
            status=StatusPagamento.CONFIRMADO,
            valor_base=valor_normalizado,
            desconto=Decimal("0.00"),
            juros=juros,
            valor_final=valor_final,
            criado_em=momento,
            codigo_transacao=f"CC-{uuid.uuid4().hex[:16].upper()}",
            data_confirmacao=momento,
            detalhes={
                "pedido_id": pedido_id,
                "titular": titular,
                "cartao_mascarado": ValidadorCartao.mascarar_numero(digitos),
                "validade": validade_normalizada,
                "parcelas": self.parcelas,
                "valor_parcela": f"{valor_parcela:.2f}",
                "com_juros": com_juros,
                "taxa_juros_mensal": str(taxa_juros) if com_juros else "0",
            },
        )


@dataclass(frozen=True)
class PagamentoPix(MetodoPagamento):
    chave_pix: str
    tipo_chave: TipoChavePix | None = None
    taxa_desconto: Decimal | int | float | str = Decimal("0.05")

    def __post_init__(self) -> None:
        if self.tipo_chave is not None and not isinstance(self.tipo_chave, TipoChavePix):
            raise PagamentoInvalidoError("tipo_chave deve ser uma instância de TipoChavePix.")
        taxa = _normalizar_decimal(
            self.taxa_desconto,
            "taxa_desconto",
            quantizacao=None,
            minimo=Decimal("0"),
        )
        if taxa >= Decimal("1"):
            raise PagamentoInvalidoError("A taxa de desconto Pix deve ser menor que 1 (100%).")
        object.__setattr__(self, "taxa_desconto", taxa)

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.PIX

    def processar(
        self,
        valor_base: Decimal,
        pedido_id: str,
        data_referencia: datetime | date | None = None,
    ) -> RegistroPagamento:
        valor_normalizado = _normalizar_decimal(
            valor_base, "valor_base", quantizacao=_CENTAVOS, estritamente_positivo=True
        )
        momento = _normalizar_datetime(data_referencia)

        tipo_identificado, chave_normalizada = ValidadorPix.identificar_e_validar(
            self.chave_pix, self.tipo_chave
        )
        taxa = self.taxa_desconto
        assert isinstance(taxa, Decimal)

        desconto = (valor_normalizado * taxa).quantize(_CENTAVOS, rounding=ROUND_HALF_UP)
        valor_final = (valor_normalizado - desconto).quantize(_CENTAVOS, rounding=ROUND_HALF_UP)
        if valor_final <= Decimal("0.00"):
            valor_final = Decimal("0.01")
            desconto = (valor_normalizado - valor_final).quantize(
                _CENTAVOS, rounding=ROUND_HALF_UP
            )

        return RegistroPagamento(
            id_pagamento=f"PAG-{uuid.uuid4().hex[:12].upper()}",
            metodo=self.tipo,
            status=StatusPagamento.CONFIRMADO,
            valor_base=valor_normalizado,
            desconto=desconto,
            juros=Decimal("0.00"),
            valor_final=valor_final,
            criado_em=momento,
            codigo_transacao=f"PIX-{uuid.uuid4().hex[:16].upper()}",
            data_confirmacao=momento,
            detalhes={
                "pedido_id": pedido_id,
                "tipo_chave": tipo_identificado.value,
                "chave_pix": chave_normalizada,
                "taxa_desconto": str(taxa),
            },
        )


@dataclass(frozen=True)
class PagamentoBoleto(MetodoPagamento):
    prazo_dias: int = 3
    data_vencimento: date | None = None

    def __post_init__(self) -> None:
        if isinstance(self.prazo_dias, bool) or not isinstance(self.prazo_dias, int):
            raise PagamentoInvalidoError("prazo_dias do boleto deve ser um número inteiro.")
        if self.prazo_dias < 0:
            raise PagamentoInvalidoError("prazo_dias do boleto não pode ser negativo.")
        if self.data_vencimento is not None and not isinstance(self.data_vencimento, date):
            raise PagamentoInvalidoError("data_vencimento deve ser uma instância de date.")

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.BOLETO

    def processar(
        self,
        valor_base: Decimal,
        pedido_id: str,
        data_referencia: datetime | date | None = None,
    ) -> RegistroPagamento:
        valor_normalizado = _normalizar_decimal(
            valor_base, "valor_base", quantizacao=_CENTAVOS, estritamente_positivo=True
        )
        momento = _normalizar_datetime(data_referencia)
        data_emissao = momento.date()

        vencimento = (
            self.data_vencimento
            if self.data_vencimento is not None
            else data_emissao + timedelta(days=self.prazo_dias)
        )
        if vencimento < data_emissao:
            raise PagamentoInvalidoError(
                "A data de vencimento do boleto não pode ser anterior à data de emissão."
            )

        codigo_barras, linha_digitavel = GeradorBoleto.gerar(valor_normalizado, vencimento)

        return RegistroPagamento(
            id_pagamento=f"PAG-{uuid.uuid4().hex[:12].upper()}",
            metodo=self.tipo,
            status=StatusPagamento.PENDENTE,
            valor_base=valor_normalizado,
            desconto=Decimal("0.00"),
            juros=Decimal("0.00"),
            valor_final=valor_normalizado,
            criado_em=momento,
            data_vencimento=vencimento,
            codigo_barras=codigo_barras,
            linha_digitavel=linha_digitavel,
            detalhes={
                "pedido_id": pedido_id,
                "data_emissao": data_emissao.isoformat(),
                "prazo_dias": (vencimento - data_emissao).days,
            },
        )


# =============================================================================
# Entidade Pedido e Máquina de Estados
# =============================================================================


class Pedido:
    """Entidade de pedido com máquina de estados estrita e histórico de transições."""

    TRANSICOES_VALIDAS: dict[EstadoPedido, frozenset[EstadoPedido]] = {
        EstadoPedido.CRIADO: frozenset({EstadoPedido.PAGO, EstadoPedido.CANCELADO}),
        EstadoPedido.PAGO: frozenset({EstadoPedido.ENVIADO, EstadoPedido.CANCELADO}),
        EstadoPedido.ENVIADO: frozenset(),
        EstadoPedido.CANCELADO: frozenset(),
    }

    def __init__(
        self,
        pedido_id: str,
        cliente: Cliente,
        itens: Sequence[ItemPedido],
        *,
        criado_em: datetime | None = None,
        observacao_inicial: str = "Pedido criado.",
    ) -> None:
        self._id = _validar_texto_nao_vazio(pedido_id, "pedido_id")
        if not isinstance(cliente, Cliente):
            raise DadosInvalidosError("cliente deve ser uma instância de Cliente.")
        self._cliente = cliente

        lista_itens = tuple(itens)
        if not lista_itens:
            raise DadosInvalidosError("O pedido deve conter ao menos um item.")
        for item in lista_itens:
            if not isinstance(item, ItemPedido):
                raise DadosInvalidosError("Todos os itens devem ser instâncias de ItemPedido.")
        self._itens: tuple[ItemPedido, ...] = lista_itens

        self._estado: EstadoPedido = EstadoPedido.CRIADO
        self._codigo_rastreamento: str | None = None
        self._pagamento_atual: RegistroPagamento | None = None
        self._historico_pagamentos: list[RegistroPagamento] = []
        self._estorno: RegistroEstorno | None = None

        momento = _normalizar_datetime(criado_em)
        obs = _validar_texto_nao_vazio(observacao_inicial, "observacao_inicial")
        self._historico_transicoes: list[RegistroTransicao] = [
            RegistroTransicao(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                data_hora=momento,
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
        total = sum((item.subtotal for item in self._itens), Decimal("0.00"))
        return total.quantize(_CENTAVOS, rounding=ROUND_HALF_UP)

    @property
    def estado(self) -> EstadoPedido:
        return self._estado

    @property
    def codigo_rastreamento(self) -> str | None:
        return self._codigo_rastreamento

    @property
    def pagamento_atual(self) -> RegistroPagamento | None:
        return self._pagamento_atual

    @property
    def historico_pagamentos(self) -> tuple[RegistroPagamento, ...]:
        return tuple(self._historico_pagamentos)

    @property
    def estorno(self) -> RegistroEstorno | None:
        return self._estorno

    @property
    def historico_transicoes(self) -> tuple[RegistroTransicao, ...]:
        return tuple(self._historico_transicoes)

    def pode_transicionar_para(self, novo_estado: EstadoPedido) -> bool:
        if not isinstance(novo_estado, EstadoPedido):
            return False
        return novo_estado in self.TRANSICOES_VALIDAS[self._estado]

    def validar_transicao(self, novo_estado: EstadoPedido) -> None:
        if not isinstance(novo_estado, EstadoPedido):
            raise DadosInvalidosError("Estado de destino inválido.")
        if not self.pode_transicionar_para(novo_estado):
            raise TransicaoEstadoInvalidaError(self._estado, novo_estado)

    def transicionar(
        self,
        novo_estado: EstadoPedido,
        observacao: str,
        data_hora: datetime | None = None,
    ) -> RegistroTransicao:
        self.validar_transicao(novo_estado)
        obs = _validar_texto_nao_vazio(observacao, "observacao")
        momento = _normalizar_datetime(data_hora)

        registro = RegistroTransicao(
            estado_anterior=self._estado,
            novo_estado=novo_estado,
            data_hora=momento,
            observacao=obs,
        )
        self._estado = novo_estado
        self._historico_transicoes.append(registro)
        return registro

    def registrar_pagamento(self, pagamento: RegistroPagamento) -> None:
        self._pagamento_atual = pagamento
        self._historico_pagamentos.append(pagamento)

    def registrar_rastreamento(self, codigo_rastreamento: str) -> None:
        self._codigo_rastreamento = _validar_texto_nao_vazio(
            codigo_rastreamento, "codigo_rastreamento"
        )

    def registrar_estorno(self, estorno: RegistroEstorno) -> None:
        self._estorno = estorno

    def gerar_resumo(self) -> dict[str, Any]:
        return {
            "id": self._id,
            "cliente": self._cliente.to_dict(),
            "itens": [item.to_dict() for item in self._itens],
            "valor_total": f"{self.valor_total:.2f}",
            "estado_atual": self._estado.value,
            "codigo_rastreamento": self._codigo_rastreamento,
            "pagamento": self._pagamento_atual.to_dict() if self._pagamento_atual else None,
            "historico_pagamentos": [p.to_dict() for p in self._historico_pagamentos],
            "estorno": self._estorno.to_dict() if self._estorno else None,
            "historico_transicoes": [t.to_dict() for t in self._historico_transicoes],
        }


# =============================================================================
# Processador de Pedidos e Pagamentos
# =============================================================================


class ProcessadorPedidos:
    """Orquestrador das operações de pedidos, pagamentos, despacho, estorno e consulta."""

    def __init__(self) -> None:
        self._pedidos: dict[str, Pedido] = {}

    def criar_pedido(
        self,
        cliente: Cliente,
        itens: Sequence[ItemPedido],
        *,
        pedido_id: str | None = None,
        criado_em: datetime | None = None,
        observacao: str = "Pedido criado.",
    ) -> Pedido:
        identificador = (
            _validar_texto_nao_vazio(pedido_id, "pedido_id")
            if pedido_id is not None
            else f"PED-{uuid.uuid4().hex[:8].upper()}"
        )
        if identificador in self._pedidos:
            raise PedidoDuplicadoError(f"Já existe um pedido com o identificador '{identificador}'.")

        pedido = Pedido(
            pedido_id=identificador,
            cliente=cliente,
            itens=itens,
            criado_em=criado_em,
            observacao_inicial=observacao,
        )
        self._pedidos[identificador] = pedido
        return pedido

    def obter_pedido(self, pedido_id: str) -> Pedido:
        identificador = _validar_texto_nao_vazio(pedido_id, "pedido_id")
        pedido = self._pedidos.get(identificador)
        if pedido is None:
            raise PedidoNaoEncontradoError(f"Pedido '{identificador}' não encontrado.")
        return pedido

    def listar_pedidos(self) -> list[Pedido]:
        return list(self._pedidos.values())

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo_pagamento: MetodoPagamento,
        *,
        data_referencia: datetime | date | None = None,
    ) -> RegistroPagamento:
        pedido = self.obter_pedido(pedido_id)
        pedido.validar_transicao(EstadoPedido.PAGO)

        if not isinstance(metodo_pagamento, MetodoPagamento):
            raise PagamentoInvalidoError(
                "metodo_pagamento deve ser uma instância de MetodoPagamento."
            )

        data_ref = _normalizar_data(data_referencia)
        pagamento_existente = pedido.pagamento_atual
        if pagamento_existente is not None and pagamento_existente.status == StatusPagamento.PENDENTE:
            if pagamento_existente.esta_vencido(data_ref):
                pagamento_existente.marcar_vencido()
            else:
                raise PagamentoPendenteExistenteError(
                    f"Pedido '{pedido.id}' já possui pagamento pendente "
                    f"({pagamento_existente.id_pagamento}) válido até "
                    f"{pagamento_existente.data_vencimento.isoformat()}."
                )

        registro = metodo_pagamento.processar(
            valor_base=pedido.valor_total,
            pedido_id=pedido.id,
            data_referencia=data_referencia,
        )
        pedido.registrar_pagamento(registro)

        if registro.status == StatusPagamento.CONFIRMADO:
            pedido.transicionar(
                EstadoPedido.PAGO,
                observacao=(
                    f"Pagamento confirmado via {registro.metodo.value} "
                    f"(transação: {registro.codigo_transacao}, "
                    f"valor final: R$ {registro.valor_final:.2f})."
                ),
                data_hora=registro.data_confirmacao,
            )

        return registro

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        *,
        data_compensacao: datetime | date | None = None,
        codigo_barras: str | None = None,
    ) -> RegistroPagamento:
        pedido = self.obter_pedido(pedido_id)
        pedido.validar_transicao(EstadoPedido.PAGO)

        pagamento = pedido.pagamento_atual
        if pagamento is None or pagamento.metodo != TipoMetodoPagamento.BOLETO:
            raise PagamentoError(f"Pedido '{pedido.id}' não possui pagamento por boleto registrado.")
        if pagamento.status != StatusPagamento.PENDENTE:
            raise PagamentoError(
                f"Boleto '{pagamento.id_pagamento}' não está pendente "
                f"(status atual: {pagamento.status.value})."
            )

        if codigo_barras is not None:
            informado_digitos = re.sub(r"\D", "", _validar_texto_nao_vazio(codigo_barras, "codigo_barras"))
            barras_digitos = pagamento.codigo_barras or ""
            linha_digitos = re.sub(r"\D", "", pagamento.linha_digitavel or "")
            if informado_digitos not in (barras_digitos, linha_digitos):
                raise PagamentoInvalidoError(
                    "Código de barras ou linha digitável não confere com o boleto emitido."
                )

        momento = _normalizar_datetime(data_compensacao)
        data_liq = momento.date()
        assert pagamento.data_vencimento is not None

        if data_liq > pagamento.data_vencimento:
            pagamento.marcar_vencido()
            raise BoletoVencidoError(pagamento.data_vencimento, data_liq)

        codigo_transacao = f"LIQ-{uuid.uuid4().hex[:16].upper()}"
        pagamento.confirmar(codigo_transacao=codigo_transacao, data_confirmacao=momento)

        pedido.transicionar(
            EstadoPedido.PAGO,
            observacao=(
                f"Compensação de boleto confirmada "
                f"(transação: {codigo_transacao}, valor: R$ {pagamento.valor_final:.2f})."
            ),
            data_hora=momento,
        )
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        *,
        observacao: str | None = None,
        data_despacho: datetime | None = None,
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        pedido.validar_transicao(EstadoPedido.ENVIADO)

        rastreamento = _validar_texto_nao_vazio(codigo_rastreamento, "codigo_rastreamento")
        obs = (
            _validar_texto_nao_vazio(observacao, "observacao")
            if observacao is not None
            else f"Pedido despachado. Código de rastreamento: {rastreamento}."
        )

        pedido.registrar_rastreamento(rastreamento)
        pedido.transicionar(EstadoPedido.ENVIADO, observacao=obs, data_hora=data_despacho)
        return pedido

    def cancelar_pedido(
        self,
        pedido_id: str,
        motivo: str = "Cancelamento solicitado.",
        *,
        data_cancelamento: datetime | None = None,
    ) -> Pedido:
        pedido = self.obter_pedido(pedido_id)
        pedido.validar_transicao(EstadoPedido.CANCELADO)

        motivo_validado = _validar_texto_nao_vazio(motivo, "motivo")
        momento = _normalizar_datetime(data_cancelamento)

        if pedido.estado == EstadoPedido.PAGO:
            pagamento = pedido.pagamento_atual
            if pagamento is None or pagamento.status != StatusPagamento.CONFIRMADO:
                raise PagamentoError(
                    f"Inconsistência ao estornar pedido '{pedido.id}': pagamento confirmado ausente."
                )

            estorno = RegistroEstorno(
                codigo_estorno=f"EST-{uuid.uuid4().hex[:16].upper()}",
                codigo_transacao_original=pagamento.codigo_transacao,
                metodo=pagamento.metodo,
                valor_estornado=pagamento.valor_final,
                motivo=motivo_validado,
                data_estorno=momento,
            )
            pagamento.estornar()
            pedido.registrar_estorno(estorno)

            obs = (
                f"Pedido cancelado com estorno integral ({estorno.codigo_estorno}, "
                f"valor: R$ {estorno.valor_estornado:.2f}). Motivo: {motivo_validado}"
            )
        else:
            if (
                pedido.pagamento_atual is not None
                and pedido.pagamento_atual.status == StatusPagamento.PENDENTE
            ):
                pedido.pagamento_atual.cancelar()
            obs = f"Pedido cancelado sem cobrança efetivada. Motivo: {motivo_validado}"

        pedido.transicionar(EstadoPedido.CANCELADO, observacao=obs, data_hora=momento)
        return pedido

    def consultar_resumo(self, pedido_id: str) -> dict[str, Any]:
        return self.obter_pedido(pedido_id).gerar_resumo()


# =============================================================================
# Demonstração e Verificação dos Fluxos
# =============================================================================


if __name__ == "__main__":
    import json

    processador = ProcessadorPedidos()
    cliente = Cliente(id="CLI-001", nome="Mariana Costa", email="mariana@exemplo.com")

    # 1. Pedido pago via Pix (desconto à vista) e despachado
    ped_pix = processador.criar_pedido(
        cliente,
        [ItemPedido("Teclado Mecânico", 1, "400.00"), ItemPedido("Mouse", 2, "100.00")],
        pedido_id="PED-PIX-01",
    )
    pag_pix = processador.processar_pagamento(
        ped_pix.id, PagamentoPix(chave_pix="mariana@exemplo.com")
    )
    assert pag_pix.status == StatusPagamento.CONFIRMADO
    assert pag_pix.desconto == Decimal("30.00")
    assert pag_pix.valor_final == Decimal("570.00")
    assert ped_pix.estado == EstadoPedido.PAGO

    processador.despachar_pedido(ped_pix.id, "BR987654321AA")
    assert ped_pix.estado == EstadoPedido.ENVIADO

    try:
        processador.cancelar_pedido(ped_pix.id)
        raise AssertionError("Deveria rejeitar cancelamento de pedido já enviado.")
    except TransicaoEstadoInvalidaError:
        pass

    # 2. Pedido pago via Cartão de Crédito parcelado com juros e cancelado com estorno
    ped_cc = processador.criar_pedido(
        cliente,
        [ItemPedido("Monitor 27\"", 1, "1200.00")],
        pedido_id="PED-CC-01",
    )
    pag_cc = processador.processar_pagamento(
        ped_cc.id,
        PagamentoCartaoCredito(
            numero_cartao="4111 1111 1111 1111",
            titular="Mariana Costa",
            validade="12/2030",
            cvv="123",
            parcelas=6,
        ),
    )
    assert pag_cc.status == StatusPagamento.CONFIRMADO
    assert pag_cc.juros == Decimal("151.39")
    assert pag_cc.valor_final == Decimal("1351.39")
    assert ped_cc.estado == EstadoPedido.PAGO

    processador.cancelar_pedido(ped_cc.id, motivo="Desistência antes da postagem.")
    assert ped_cc.estado == EstadoPedido.CANCELADO
    assert ped_cc.estorno is not None
    assert ped_cc.estorno.valor_estornado == Decimal("1351.39")

    # 3. Pedido com Boleto: pendente -> bloqueio de envio -> compensação -> envio
    ped_bol = processador.criar_pedido(
        cliente,
        [ItemPedido("Cadeira Ergonômica", 1, "800.00")],
        pedido_id="PED-BOL-01",
    )
    pag_bol = processador.processar_pagamento(ped_bol.id, PagamentoBoleto(prazo_dias=3))
    assert pag_bol.status == StatusPagamento.PENDENTE
    assert ped_bol.estado == EstadoPedido.CRIADO
    assert pag_bol.codigo_barras is not None and len(pag_bol.codigo_barras) == 44

    try:
        processador.despachar_pedido(ped_bol.id, "BR000111222BB")
        raise AssertionError("Deveria rejeitar envio de pedido com boleto pendente.")
    except TransicaoEstadoInvalidaError:
        pass

    processador.confirmar_compensacao_boleto(
        ped_bol.id,
        data_compensacao=pag_bol.data_vencimento,
        codigo_barras=pag_bol.linha_digitavel,
    )
    assert ped_bol.estado == EstadoPedido.PAGO
    processador.despachar_pedido(ped_bol.id, "BR000111222BB")
    assert ped_bol.estado == EstadoPedido.ENVIADO

    # 4. Liquidação de boleto vencido
    ped_venc = processador.criar_pedido(
        cliente,
        [ItemPedido("Webcam HD", 1, "200.00")],
        pedido_id="PED-BOL-02",
    )
    pag_venc = processador.processar_pagamento(ped_venc.id, PagamentoBoleto(prazo_dias=1))
    assert pag_venc.data_vencimento is not None
    try:
        processador.confirmar_compensacao_boleto(
            ped_venc.id,
            data_compensacao=pag_venc.data_vencimento + timedelta(days=2),
        )
        raise AssertionError("Deveria rejeitar boleto vencido.")
    except BoletoVencidoError:
        assert pag_venc.status == StatusPagamento.VENCIDO
        assert ped_venc.estado == EstadoPedido.CRIADO

    print("Resumo do pedido com estorno:")
    print(json.dumps(processador.consultar_resumo("PED-CC-01"), indent=2, ensure_ascii=False))
