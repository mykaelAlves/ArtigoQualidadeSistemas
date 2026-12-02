"""Sistema de Processador de Pedidos e Pagamentos em Python 3 (biblioteca padrão)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import re
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple, Union
import uuid


QUANTIZE_CENTAVOS = Decimal("0.01")
DATA_BASE_BOLETO_ANTIGA = date(1997, 10, 7)
DATA_RESET_BOLETO_2025 = date(2025, 2, 22)


def _agora() -> datetime:
    """Retorna o timestamp atual com informação de fuso horário local."""
    return datetime.now().astimezone()


def _para_decimal(valor: Union[Decimal, int, float, str], campo: str) -> Decimal:
    """Converte um valor numérico para Decimal finito."""
    if isinstance(valor, bool):
        raise ValidacaoPedidoError(f"O campo '{campo}' não pode ser booleano.")
    try:
        resultado = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise ValidacaoPedidoError(
            f"Valor inválido para '{campo}': {valor!r}."
        ) from exc
    if not resultado.is_finite():
        raise ValidacaoPedidoError(f"O campo '{campo}' deve ser um número finito.")
    return resultado


def _para_valor_monetario(
    valor: Union[Decimal, int, float, str],
    campo: str,
    permitir_zero: bool = False,
) -> Decimal:
    """Converte e valida um valor monetário com precisão de 2 casas decimais."""
    dec = _para_decimal(valor, campo).quantize(
        QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
    )
    if permitir_zero:
        if dec < Decimal("0.00"):
            raise ValidacaoPedidoError(f"O campo '{campo}' não pode ser negativo.")
    elif dec <= Decimal("0.00"):
        raise ValidacaoPedidoError(f"O campo '{campo}' deve ser maior que zero.")
    return dec


# ---------------------------------------------------------------------------
# Exceções de Domínio
# ---------------------------------------------------------------------------


class ProcessadorPedidosError(Exception):
    """Exceção base do sistema de processamento de pedidos e pagamentos."""


class PedidoError(ProcessadorPedidosError):
    """Exceção base relacionada a operações de pedidos."""


class PedidoNaoEncontradoError(PedidoError):
    """Lançada quando um pedido não é localizado pelo identificador."""


class ValidacaoPedidoError(PedidoError):
    """Lançada quando os dados de um pedido ou operação são inválidos."""


class TransicaoEstadoInvalidaError(PedidoError):
    """Lançada quando uma transição de estado violar a máquina de estados."""

    def __init__(
        self,
        estado_atual: "EstadoPedido",
        estado_destino: "EstadoPedido",
        mensagem: Optional[str] = None,
    ) -> None:
        self.estado_atual = estado_atual
        self.estado_destino = estado_destino
        detalhe = mensagem or (
            f"Transição inválida de '{estado_atual.value}' para '{estado_destino.value}'."
        )
        super().__init__(detalhe)


class PagamentoError(ProcessadorPedidosError):
    """Exceção base relacionada a processamento e validação de pagamentos."""


class DadosPagamentoInvalidosError(PagamentoError):
    """Lançada quando dados do método de pagamento são inválidos."""


class BoletoVencidoError(PagamentoError):
    """Lançada ao tentar liquidar um boleto após a data de vencimento."""


class PagamentoNaoPendenteError(PagamentoError):
    """Lançada quando não há pagamento pendente elegível para liquidação."""


# ---------------------------------------------------------------------------
# Enumerações
# ---------------------------------------------------------------------------


class EstadoPedido(Enum):
    """Estados permitidos no ciclo de vida de um pedido."""

    CRIADO = "CRIADO"
    PAGO = "PAGO"
    ENVIADO = "ENVIADO"
    CANCELADO = "CANCELADO"


class StatusPagamento(Enum):
    """Estados possíveis de um registro de pagamento."""

    PENDENTE = "PENDENTE"
    CONFIRMADO = "CONFIRMADO"
    CANCELADO = "CANCELADO"
    EXPIRADO = "EXPIRADO"
    ESTORNADO = "ESTORNADO"


class TipoMetodoPagamento(Enum):
    """Métodos de pagamento suportados pelo processador."""

    CARTAO_CREDITO = "CARTAO_CREDITO"
    PIX = "PIX"
    BOLETO = "BOLETO"


class TipoChavePix(Enum):
    """Formatos reconhecidos de chave Pix."""

    CPF = "CPF"
    EMAIL = "EMAIL"
    TELEFONE = "TELEFONE"
    ALEATORIA = "ALEATORIA"


# ---------------------------------------------------------------------------
# Utilitários de Validação e Cálculo Financeiro / Bancário
# ---------------------------------------------------------------------------


def _luhn_valido(numero_digitos: str) -> bool:
    """Valida número de cartão usando o algoritmo de Luhn (módulo 10)."""
    if not numero_digitos.isdigit() or not (13 <= len(numero_digitos) <= 19):
        return False
    if set(numero_digitos) == {"0"}:
        return False

    soma = 0
    dobrar = False
    for caractere in reversed(numero_digitos):
        digito = ord(caractere) - 48
        if dobrar:
            digito *= 2
            if digito > 9:
                digito -= 9
        soma += digito
        dobrar = not dobrar
    return soma % 10 == 0


def _cpf_valido(cpf_digitos: str) -> bool:
    """Valida CPF com 11 dígitos e dígitos verificadores."""
    if len(cpf_digitos) != 11 or not cpf_digitos.isdigit():
        return False
    if len(set(cpf_digitos)) == 1:
        return False

    soma1 = sum(int(cpf_digitos[i]) * (10 - i) for i in range(9))
    dv1 = (soma1 * 10) % 11
    if dv1 == 10:
        dv1 = 0
    if dv1 != int(cpf_digitos[9]):
        return False

    soma2 = sum(int(cpf_digitos[i]) * (11 - i) for i in range(10))
    dv2 = (soma2 * 10) % 11
    if dv2 == 10:
        dv2 = 0
    return dv2 == int(cpf_digitos[10])


def _identificar_e_validar_chave_pix(
    chave: str,
    tipo_esperado: Optional[TipoChavePix] = None,
) -> Tuple[TipoChavePix, str]:
    """Identifica e valida o formato da chave Pix (CPF, e-mail, telefone ou aleatória)."""
    if not isinstance(chave, str) or not chave.strip():
        raise DadosPagamentoInvalidosError("A chave Pix deve ser uma string não vazia.")

    chave_limpa = chave.strip()
    tipo_detectado: Optional[TipoChavePix] = None
    chave_normalizada = chave_limpa

    if re.fullmatch(r"\d{11}|\d{3}\.\d{3}\.\d{3}-\d{2}", chave_limpa):
        digitos_cpf = re.sub(r"\D", "", chave_limpa)
        if not _cpf_valido(digitos_cpf):
            raise DadosPagamentoInvalidosError(
                f"Chave Pix CPF inválida: '{chave_limpa}'."
            )
        tipo_detectado = TipoChavePix.CPF
        chave_normalizada = digitos_cpf
    elif "@" in chave_limpa:
        if len(chave_limpa) > 254 or ".." in chave_limpa:
            raise DadosPagamentoInvalidosError(
                f"Chave Pix e-mail inválida: '{chave_limpa}'."
            )
        if not re.fullmatch(
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", chave_limpa
        ):
            raise DadosPagamentoInvalidosError(
                f"Chave Pix e-mail inválida: '{chave_limpa}'."
            )
        local, dominio = chave_limpa.split("@", 1)
        if local.startswith(".") or local.endswith(".") or dominio.startswith("."):
            raise DadosPagamentoInvalidosError(
                f"Chave Pix e-mail inválida: '{chave_limpa}'."
            )
        tipo_detectado = TipoChavePix.EMAIL
        chave_normalizada = chave_limpa.lower()
    elif re.fullmatch(r"\+[1-9]\d{7,14}", chave_limpa) or re.fullmatch(
        r"\(\d{2}\)\s?9?\d{4}-\d{4}", chave_limpa
    ):
        tipo_detectado = TipoChavePix.TELEFONE
        if chave_limpa.startswith("+"):
            chave_normalizada = chave_limpa
        else:
            chave_normalizada = "+55" + re.sub(r"\D", "", chave_limpa)
    elif re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
        chave_limpa,
    ):
        tipo_detectado = TipoChavePix.ALEATORIA
        chave_normalizada = chave_limpa.lower()
    else:
        raise DadosPagamentoInvalidosError(
            f"Formato de chave Pix não reconhecido: '{chave_limpa}'."
        )

    if tipo_esperado is not None and tipo_detectado != tipo_esperado:
        raise DadosPagamentoInvalidosError(
            f"A chave Pix '{chave_limpa}' é do tipo '{tipo_detectado.value}', "
            f"mas era esperado '{tipo_esperado.value}'."
        )

    return tipo_detectado, chave_normalizada


def _modulo_10_boleto(bloco: str) -> int:
    """Calcula dígito verificador módulo 10 para campos da linha digitável."""
    soma = 0
    multiplicador = 2
    for caractere in reversed(bloco):
        produto = int(caractere) * multiplicador
        if produto > 9:
            produto = (produto // 10) + (produto % 10)
        soma += produto
        multiplicador = 1 if multiplicador == 2 else 2
    resto = soma % 10
    return 0 if resto == 0 else 10 - resto


def _modulo_11_boleto(bloco: str) -> int:
    """Calcula dígito verificador geral módulo 11 conforme padrão FEBRABAN."""
    soma = 0
    peso = 2
    for caractere in reversed(bloco):
        soma += int(caractere) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    dv = 11 - resto
    if dv in (0, 1, 10, 11):
        return 1
    return dv


def _calcular_fator_vencimento(data_vencimento: date) -> str:
    """Calcula o fator de vencimento de 4 dígitos (padrão FEBRABAN)."""
    if data_vencimento >= DATA_RESET_BOLETO_2025:
        dias = (data_vencimento - DATA_RESET_BOLETO_2025).days
        fator = 1000 + (dias % 9000)
    elif data_vencimento >= DATA_BASE_BOLETO_ANTIGA:
        fator = (data_vencimento - DATA_BASE_BOLETO_ANTIGA).days
    else:
        fator = 0
    return f"{fator:04d}"


def _gerar_codigos_boleto(
    codigo_banco: str,
    valor: Decimal,
    data_vencimento: date,
    nosso_numero: str,
) -> Tuple[str, str]:
    """Gera código de barras (44 dígitos) e linha digitável formatada (47 dígitos)."""
    valor_centavos = int((valor * 100).to_integral_value(rounding=ROUND_HALF_UP))
    if valor_centavos > 9_999_999_999:
        raise DadosPagamentoInvalidosError(
            "O valor excede o limite suportado para emissão de boleto."
        )

    moeda = "9"
    fator = _calcular_fator_vencimento(data_vencimento)
    valor_str = f"{valor_centavos:010d}"
    campo_livre = re.sub(r"\D", "", nosso_numero).zfill(25)[-25:]

    sem_dv = f"{codigo_banco}{moeda}{fator}{valor_str}{campo_livre}"
    dv_geral = str(_modulo_11_boleto(sem_dv))
    codigo_barras = f"{codigo_banco}{moeda}{dv_geral}{fator}{valor_str}{campo_livre}"

    campo1_base = codigo_barras[0:4] + codigo_barras[19:24]
    dv1 = _modulo_10_boleto(campo1_base)
    campo1 = f"{campo1_base[:5]}.{campo1_base[5:]}{dv1}"

    campo2_base = codigo_barras[24:34]
    dv2 = _modulo_10_boleto(campo2_base)
    campo2 = f"{campo2_base[:5]}.{campo2_base[5:]}{dv2}"

    campo3_base = codigo_barras[34:44]
    dv3 = _modulo_10_boleto(campo3_base)
    campo3 = f"{campo3_base[:5]}.{campo3_base[5:]}{dv3}"

    campo4 = codigo_barras[4]
    campo5 = codigo_barras[5:19]
    linha_digitavel = f"{campo1} {campo2} {campo3} {campo4} {campo5}"
    return codigo_barras, linha_digitavel


# ---------------------------------------------------------------------------
# Modelos do Pedido e Máquina de Estados
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Cliente:
    """Representa o cliente associado a um pedido."""

    nome: str
    documento: Optional[str] = None
    email: Optional[str] = None
    id: str = field(default_factory=lambda: f"CLI-{uuid.uuid4().hex[:8].upper()}")

    def __post_init__(self) -> None:
        if not isinstance(self.nome, str) or not self.nome.strip():
            raise ValidacaoPedidoError("O nome do cliente deve ser informado.")
        if not isinstance(self.id, str) or not self.id.strip():
            raise ValidacaoPedidoError("O identificador do cliente não pode ser vazio.")
        object.__setattr__(self, "nome", self.nome.strip())
        object.__setattr__(self, "id", self.id.strip())
        if self.documento is not None:
            object.__setattr__(self, "documento", self.documento.strip())
        if self.email is not None:
            object.__setattr__(self, "email", self.email.strip())


@dataclass(frozen=True)
class ItemPedido:
    """Representa um item de produto dentro de um pedido."""

    produto: str
    quantidade: int
    preco_unitario: Union[Decimal, int, float, str]

    def __post_init__(self) -> None:
        if not isinstance(self.produto, str) or not self.produto.strip():
            raise ValidacaoPedidoError("O nome do produto deve ser informado.")
        if (
            not isinstance(self.quantidade, int)
            or isinstance(self.quantidade, bool)
            or self.quantidade <= 0
        ):
            raise ValidacaoPedidoError(
                "A quantidade do item deve ser um número inteiro positivo."
            )
        preco = _para_valor_monetario(self.preco_unitario, "preco_unitario")
        object.__setattr__(self, "produto", self.produto.strip())
        object.__setattr__(self, "preco_unitario", preco)

    @property
    def subtotal(self) -> Decimal:
        """Calcula o subtotal do item (quantidade x preço unitário)."""
        return (self.preco_unitario * Decimal(self.quantidade)).quantize(
            QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
        )


@dataclass(frozen=True)
class TransicaoEstado:
    """Registro imutável de uma mudança de estado no histórico do pedido."""

    estado_anterior: Optional[EstadoPedido]
    novo_estado: EstadoPedido
    data_hora: datetime
    observacao: str


@dataclass(frozen=True)
class DadosEnvio:
    """Informações logísticas de despacho de um pedido pago."""

    codigo_rastreamento: str
    data_envio: datetime
    transportadora: Optional[str] = None


@dataclass(frozen=True)
class RegistroEstorno:
    """Registro de estorno executado quando um pedido pago é cancelado."""

    codigo_estorno: str
    valor_estornado: Decimal
    metodo_original: TipoMetodoPagamento
    codigo_transacao_original: str
    data_hora: datetime
    motivo: str


@dataclass
class RegistroPagamento:
    """Registro completo de uma tentativa ou confirmação de pagamento."""

    id: str
    pedido_id: str
    metodo: TipoMetodoPagamento
    status: StatusPagamento
    valor_original: Decimal
    desconto: Decimal
    juros: Decimal
    valor_final: Decimal
    data_criacao: datetime
    codigo_transacao: Optional[str] = None
    data_confirmacao: Optional[datetime] = None
    detalhes: Dict[str, Any] = field(default_factory=dict)
    estorno: Optional[RegistroEstorno] = None


class MaquinaEstadosPedido:
    """Máquina de estados estrita para controlar o ciclo de vida de pedidos."""

    TRANSICOES_VALIDAS: Dict[EstadoPedido, FrozenSet[EstadoPedido]] = {
        EstadoPedido.CRIADO: frozenset({EstadoPedido.PAGO, EstadoPedido.CANCELADO}),
        EstadoPedido.PAGO: frozenset({EstadoPedido.ENVIADO, EstadoPedido.CANCELADO}),
        EstadoPedido.ENVIADO: frozenset(),
        EstadoPedido.CANCELADO: frozenset(),
    }

    @classmethod
    def pode_transicionar(cls, origem: EstadoPedido, destino: EstadoPedido) -> bool:
        """Verifica se a transição origem -> destino é permitida."""
        return destino in cls.TRANSICOES_VALIDAS.get(origem, frozenset())

    @classmethod
    def validar_transicao(cls, origem: EstadoPedido, destino: EstadoPedido) -> None:
        """Valida a transição e lança TransicaoEstadoInvalidaError se proibida."""
        if not cls.pode_transicionar(origem, destino):
            raise TransicaoEstadoInvalidaError(origem, destino)


@dataclass(frozen=True)
class ResumoPedido:
    """Visão consolidada do pedido com dados financeiros, envio e histórico."""

    pedido_id: str
    cliente: Cliente
    estado_atual: EstadoPedido
    data_criacao: datetime
    itens: Tuple[ItemPedido, ...]
    valor_total: Decimal
    pagamento_atual: Optional[RegistroPagamento]
    historico_pagamentos: Tuple[RegistroPagamento, ...]
    dados_envio: Optional[DadosEnvio]
    estorno: Optional[RegistroEstorno]
    historico_transicoes: Tuple[TransicaoEstado, ...]

    def to_dict(self) -> Dict[str, Any]:
        """Converte o resumo do pedido para dicionário serializável."""
        return {
            "pedido_id": self.pedido_id,
            "cliente": {
                "id": self.cliente.id,
                "nome": self.cliente.nome,
                "documento": self.cliente.documento,
                "email": self.cliente.email,
            },
            "estado_atual": self.estado_atual.value,
            "data_criacao": self.data_criacao.isoformat(),
            "itens": [
                {
                    "produto": item.produto,
                    "quantidade": item.quantidade,
                    "preco_unitario": str(item.preco_unitario),
                    "subtotal": str(item.subtotal),
                }
                for item in self.itens
            ],
            "valor_total": str(self.valor_total),
            "pagamento": (
                {
                    "id": self.pagamento_atual.id,
                    "metodo": self.pagamento_atual.metodo.value,
                    "status": self.pagamento_atual.status.value,
                    "valor_original": str(self.pagamento_atual.valor_original),
                    "desconto": str(self.pagamento_atual.desconto),
                    "juros": str(self.pagamento_atual.juros),
                    "valor_final": str(self.pagamento_atual.valor_final),
                    "codigo_transacao": self.pagamento_atual.codigo_transacao,
                    "data_criacao": self.pagamento_atual.data_criacao.isoformat(),
                    "data_confirmacao": (
                        self.pagamento_atual.data_confirmacao.isoformat()
                        if self.pagamento_atual.data_confirmacao
                        else None
                    ),
                    "detalhes": dict(self.pagamento_atual.detalhes),
                }
                if self.pagamento_atual
                else None
            ),
            "estorno": (
                {
                    "codigo_estorno": self.estorno.codigo_estorno,
                    "valor_estornado": str(self.estorno.valor_estornado),
                    "metodo_original": self.estorno.metodo_original.value,
                    "codigo_transacao_original": self.estorno.codigo_transacao_original,
                    "data_hora": self.estorno.data_hora.isoformat(),
                    "motivo": self.estorno.motivo,
                }
                if self.estorno
                else None
            ),
            "dados_envio": (
                {
                    "codigo_rastreamento": self.dados_envio.codigo_rastreamento,
                    "transportadora": self.dados_envio.transportadora,
                    "data_envio": self.dados_envio.data_envio.isoformat(),
                }
                if self.dados_envio
                else None
            ),
            "historico_transicoes": [
                {
                    "estado_anterior": (
                        t.estado_anterior.value if t.estado_anterior else None
                    ),
                    "novo_estado": t.novo_estado.value,
                    "data_hora": t.data_hora.isoformat(),
                    "observacao": t.observacao,
                }
                for t in self.historico_transicoes
            ],
        }

    def formatar(self) -> str:
        """Formata o resumo completo do pedido em texto legível."""
        linhas = [
            f"=== RESUMO DO PEDIDO {self.pedido_id} ===",
            f"Estado Atual: {self.estado_atual.value}",
            f"Cliente: {self.cliente.nome} ({self.cliente.id})",
            f"Data de Criação: {self.data_criacao.strftime('%Y-%m-%d %H:%M:%S %z')}",
            "Itens:",
        ]
        for item in self.itens:
            linhas.append(
                f"  - {item.produto}: {item.quantidade}x R$ {item.preco_unitario:.2f} "
                f"= R$ {item.subtotal:.2f}"
            )
        linhas.append(f"Valor Total dos Itens: R$ {self.valor_total:.2f}")

        if self.pagamento_atual:
            pgto = self.pagamento_atual
            linhas.extend(
                [
                    "Pagamento:",
                    f"  Método: {pgto.metodo.value} | Status: {pgto.status.value}",
                    (
                        f"  Original: R$ {pgto.valor_original:.2f} | "
                        f"Desconto: R$ {pgto.desconto:.2f} | "
                        f"Juros: R$ {pgto.juros:.2f} | "
                        f"Final: R$ {pgto.valor_final:.2f}"
                    ),
                ]
            )
            if pgto.codigo_transacao:
                linhas.append(f"  Código de Transação: {pgto.codigo_transacao}")
            for chave, valor in pgto.detalhes.items():
                linhas.append(f"  {chave}: {valor}")

        if self.estorno:
            linhas.extend(
                [
                    "Estorno:",
                    f"  Código: {self.estorno.codigo_estorno} | "
                    f"Valor: R$ {self.estorno.valor_estornado:.2f}",
                    f"  Motivo: {self.estorno.motivo}",
                ]
            )

        if self.dados_envio:
            linhas.extend(
                [
                    "Envio:",
                    f"  Código de Rastreamento: {self.dados_envio.codigo_rastreamento}",
                    f"  Transportadora: {self.dados_envio.transportadora or 'Não informada'}",
                ]
            )

        linhas.append("Histórico de Transições:")
        for transicao in self.historico_transicoes:
            origem = (
                transicao.estado_anterior.value
                if transicao.estado_anterior
                else "INICIAL"
            )
            linhas.append(
                f"  [{transicao.data_hora.strftime('%Y-%m-%d %H:%M:%S')}] "
                f"{origem} -> {transicao.novo_estado.value}: {transicao.observacao}"
            )
        return "\n".join(linhas)

    def __str__(self) -> str:
        return self.formatar()


class Pedido:
    """Entidade de pedido com máquina de estados estrita e trilha de auditoria."""

    def __init__(
        self,
        cliente: Cliente,
        itens: Sequence[ItemPedido],
        pedido_id: Optional[str] = None,
        observacao_criacao: str = "Pedido criado.",
        data_criacao: Optional[datetime] = None,
    ) -> None:
        if not isinstance(cliente, Cliente):
            raise ValidacaoPedidoError("O cliente deve ser uma instância de Cliente.")
        if not itens:
            raise ValidacaoPedidoError("O pedido deve conter pelo menos um item.")

        itens_validados: List[ItemPedido] = []
        for item in itens:
            if not isinstance(item, ItemPedido):
                raise ValidacaoPedidoError(
                    "Todos os itens do pedido devem ser instâncias de ItemPedido."
                )
            itens_validados.append(item)

        if pedido_id is not None:
            if not isinstance(pedido_id, str) or not pedido_id.strip():
                raise ValidacaoPedidoError("O identificador do pedido não pode ser vazio.")
            id_normalizado = pedido_id.strip()
        else:
            id_normalizado = f"PED-{uuid.uuid4().hex[:10].upper()}"

        agora = data_criacao or _agora()
        self._id = id_normalizado
        self._cliente = cliente
        self._itens: Tuple[ItemPedido, ...] = tuple(itens_validados)
        self._valor_total: Decimal = sum(
            (item.subtotal for item in self._itens), Decimal("0.00")
        ).quantize(QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP)
        self._data_criacao = agora
        self._estado = EstadoPedido.CRIADO
        self._historico_transicoes: List[TransicaoEstado] = [
            TransicaoEstado(
                estado_anterior=None,
                novo_estado=EstadoPedido.CRIADO,
                data_hora=agora,
                observacao=observacao_criacao,
            )
        ]
        self._pagamento_atual: Optional[RegistroPagamento] = None
        self._historico_pagamentos: List[RegistroPagamento] = []
        self._dados_envio: Optional[DadosEnvio] = None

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
    def data_criacao(self) -> datetime:
        return self._data_criacao

    @property
    def estado(self) -> EstadoPedido:
        return self._estado

    @property
    def historico_transicoes(self) -> Tuple[TransicaoEstado, ...]:
        return tuple(self._historico_transicoes)

    @property
    def pagamento_atual(self) -> Optional[RegistroPagamento]:
        return self._pagamento_atual

    @property
    def historico_pagamentos(self) -> Tuple[RegistroPagamento, ...]:
        return tuple(self._historico_pagamentos)

    @property
    def dados_envio(self) -> Optional[DadosEnvio]:
        return self._dados_envio

    def transicionar(
        self,
        novo_estado: EstadoPedido,
        observacao: str,
        data_hora: Optional[datetime] = None,
    ) -> TransicaoEstado:
        """Executa uma transição de estado validada pela máquina de estados."""
        MaquinaEstadosPedido.validar_transicao(self._estado, novo_estado)
        if not isinstance(observacao, str) or not observacao.strip():
            raise ValidacaoPedidoError(
                "A observação da transição de estado não pode ser vazia."
            )
        transicao = TransicaoEstado(
            estado_anterior=self._estado,
            novo_estado=novo_estado,
            data_hora=data_hora or _agora(),
            observacao=observacao.strip(),
        )
        self._estado = novo_estado
        self._historico_transicoes.append(transicao)
        return transicao

    def registrar_pagamento(self, registro: RegistroPagamento) -> None:
        """Associa uma nova tentativa/confirmação de pagamento ao pedido."""
        if self._estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(
                self._estado,
                EstadoPedido.PAGO,
                f"Pedido '{self._id}' no estado '{self._estado.value}' não aceita pagamento.",
            )
        if (
            self._pagamento_atual is not None
            and self._pagamento_atual.status == StatusPagamento.PENDENTE
        ):
            self._pagamento_atual.status = StatusPagamento.CANCELADO

        self._pagamento_atual = registro
        self._historico_pagamentos.append(registro)

    def registrar_envio(
        self,
        codigo_rastreamento: str,
        transportadora: Optional[str] = None,
        observacao: Optional[str] = None,
        data_envio: Optional[datetime] = None,
    ) -> DadosEnvio:
        """Registra o despacho do pedido pago com código de rastreamento."""
        if (
            not isinstance(codigo_rastreamento, str)
            or not codigo_rastreamento.strip()
        ):
            raise ValidacaoPedidoError("O código de rastreamento deve ser informado.")

        MaquinaEstadosPedido.validar_transicao(self._estado, EstadoPedido.ENVIADO)
        agora = data_envio or _agora()
        codigo_limpo = codigo_rastreamento.strip()
        transp_limpa = (
            transportadora.strip()
            if isinstance(transportadora, str) and transportadora.strip()
            else None
        )
        obs = observacao or f"Pedido despachado. Rastreamento: {codigo_limpo}."
        self.transicionar(EstadoPedido.ENVIADO, obs, data_hora=agora)
        self._dados_envio = DadosEnvio(
            codigo_rastreamento=codigo_limpo,
            data_envio=agora,
            transportadora=transp_limpa,
        )
        return self._dados_envio

    def gerar_resumo(self) -> ResumoPedido:
        """Gera um snapshot completo do pedido para consulta."""
        estorno = self._pagamento_atual.estorno if self._pagamento_atual else None
        return ResumoPedido(
            pedido_id=self._id,
            cliente=self._cliente,
            estado_atual=self._estado,
            data_criacao=self._data_criacao,
            itens=self._itens,
            valor_total=self._valor_total,
            pagamento_atual=self._pagamento_atual,
            historico_pagamentos=tuple(self._historico_pagamentos),
            dados_envio=self._dados_envio,
            estorno=estorno,
            historico_transicoes=tuple(self._historico_transicoes),
        )


# ---------------------------------------------------------------------------
# Métodos de Pagamento (Estratégias Orientadas a Objetos)
# ---------------------------------------------------------------------------


class MetodoPagamento(ABC):
    """Interface abstrata para estratégias de processamento de pagamento."""

    @property
    @abstractmethod
    def tipo(self) -> TipoMetodoPagamento:
        """Retorna o tipo do método de pagamento."""

    @abstractmethod
    def processar(
        self,
        pedido: Pedido,
        data_referencia: Optional[datetime] = None,
    ) -> RegistroPagamento:
        """Valida e processa o pagamento para o pedido informado."""


@dataclass(frozen=True)
class PagamentoCartaoCredito(MetodoPagamento):
    """Pagamento por Cartão de Crédito com Luhn, validade, CVV, parcelas e juros."""

    numero_cartao: str = field(repr=False)
    titular: str
    validade: str
    cvv: str = field(repr=False)
    parcelas: int = 1
    max_parcelas: int = 12
    parcelas_sem_juros: int = 3
    valor_minimo_parcela: Union[Decimal, int, float, str] = Decimal("10.00")
    taxa_juros_mensal: Union[Decimal, int, float, str] = Decimal("0.02")

    def __post_init__(self) -> None:
        if not isinstance(self.titular, str) or not self.titular.strip():
            raise DadosPagamentoInvalidosError(
                "O nome do titular do cartão deve ser informado."
            )
        if not isinstance(self.numero_cartao, str):
            raise DadosPagamentoInvalidosError("O número do cartão deve ser texto.")
        numero_limpo = re.sub(r"[\s-]+", "", self.numero_cartao.strip())
        if not _luhn_valido(numero_limpo):
            raise DadosPagamentoInvalidosError(
                "Número de cartão inválido pela verificação de Luhn."
            )

        if not isinstance(self.validade, str):
            raise DadosPagamentoInvalidosError(
                "A data de validade deve ser informada no formato MM/AA ou MM/AAAA."
            )
        validade_limpa = self.validade.strip()
        match_validade = re.fullmatch(
            r"(0[1-9]|1[0-2])/(\d{2}|\d{4})", validade_limpa
        )
        if not match_validade:
            raise DadosPagamentoInvalidosError(
                "Data de validade inválida. Utilize o formato MM/AA ou MM/AAAA."
            )

        if not isinstance(self.cvv, str) or not re.fullmatch(
            r"\d{3,4}", self.cvv.strip()
        ):
            raise DadosPagamentoInvalidosError(
                "CVV inválido. Deve conter 3 ou 4 dígitos numéricos."
            )

        if (
            not isinstance(self.max_parcelas, int)
            or isinstance(self.max_parcelas, bool)
            or self.max_parcelas < 1
        ):
            raise DadosPagamentoInvalidosError(
                "O máximo de parcelas deve ser um inteiro >= 1."
            )
        if (
            not isinstance(self.parcelas_sem_juros, int)
            or isinstance(self.parcelas_sem_juros, bool)
            or self.parcelas_sem_juros < 1
        ):
            raise DadosPagamentoInvalidosError(
                "O limite de parcelas sem juros deve ser um inteiro >= 1."
            )
        if (
            not isinstance(self.parcelas, int)
            or isinstance(self.parcelas, bool)
            or not (1 <= self.parcelas <= self.max_parcelas)
        ):
            raise DadosPagamentoInvalidosError(
                f"Número de parcelas inválido ({self.parcelas}). "
                f"Permitido de 1 até {self.max_parcelas}."
            )

        min_parcela = _para_valor_monetario(
            self.valor_minimo_parcela, "valor_minimo_parcela"
        )
        taxa = _para_decimal(self.taxa_juros_mensal, "taxa_juros_mensal")
        if taxa < Decimal("0"):
            raise DadosPagamentoInvalidosError(
                "A taxa de juros mensal não pode ser negativa."
            )

        object.__setattr__(self, "numero_cartao", numero_limpo)
        object.__setattr__(self, "titular", self.titular.strip())
        object.__setattr__(self, "validade", validade_limpa)
        object.__setattr__(self, "cvv", self.cvv.strip())
        object.__setattr__(self, "valor_minimo_parcela", min_parcela)
        object.__setattr__(self, "taxa_juros_mensal", taxa)

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.CARTAO_CREDITO

    def _validar_validade(self, data_referencia: date) -> Tuple[int, int]:
        mes_str, ano_str = self.validade.split("/")
        mes = int(mes_str)
        ano = 2000 + int(ano_str) if len(ano_str) == 2 else int(ano_str)
        if (ano, mes) < (data_referencia.year, data_referencia.month):
            raise DadosPagamentoInvalidosError(
                f"Cartão vencido em {self.validade}."
            )
        return mes, ano

    def _calcular_parcelamento(
        self, valor_base: Decimal
    ) -> Tuple[Decimal, Decimal, Decimal]:
        """Retorna (juros, valor_final, valor_parcela)."""
        if self.parcelas <= self.parcelas_sem_juros or self.taxa_juros_mensal == 0:
            juros = Decimal("0.00")
            valor_final = valor_base
            valor_parcela = (valor_final / Decimal(self.parcelas)).quantize(
                QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
            )
        else:
            taxa = self.taxa_juros_mensal
            fator = (Decimal("1") + taxa) ** self.parcelas
            parcela_exata = valor_base * (taxa * fator) / (fator - Decimal("1"))
            valor_parcela = parcela_exata.quantize(
                QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
            )
            valor_final = (valor_parcela * Decimal(self.parcelas)).quantize(
                QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
            )
            if valor_final < valor_base:
                valor_final = valor_base
            juros = (valor_final - valor_base).quantize(
                QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
            )

        if valor_parcela < self.valor_minimo_parcela:
            raise DadosPagamentoInvalidosError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo "
                f"permitido de R$ {self.valor_minimo_parcela:.2f}."
            )
        return juros, valor_final, valor_parcela

    def processar(
        self,
        pedido: Pedido,
        data_referencia: Optional[datetime] = None,
    ) -> RegistroPagamento:
        agora = data_referencia or _agora()
        self._validar_validade(agora.date())
        juros, valor_final, valor_parcela = self._calcular_parcelamento(
            pedido.valor_total
        )

        codigo_transacao = f"CC-{uuid.uuid4().hex[:16].upper()}"
        cartao_mascarado = f"**** **** **** {self.numero_cartao[-4:]}"
        return RegistroPagamento(
            id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            pedido_id=pedido.id,
            metodo=self.tipo,
            status=StatusPagamento.CONFIRMADO,
            valor_original=pedido.valor_total,
            desconto=Decimal("0.00"),
            juros=juros,
            valor_final=valor_final,
            data_criacao=agora,
            codigo_transacao=codigo_transacao,
            data_confirmacao=agora,
            detalhes={
                "titular": self.titular,
                "cartao_mascarado": cartao_mascarado,
                "validade": self.validade,
                "parcelas": self.parcelas,
                "valor_parcela": str(valor_parcela),
                "com_juros": juros > Decimal("0.00"),
                "taxa_juros_mensal": (
                    str(self.taxa_juros_mensal)
                    if juros > Decimal("0.00")
                    else "0"
                ),
            },
        )


@dataclass(frozen=True)
class PagamentoPix(MetodoPagamento):
    """Pagamento instantâneo via Pix com validação de chave e desconto à vista."""

    chave_pix: str
    tipo_chave_esperado: Optional[TipoChavePix] = None
    percentual_desconto: Union[Decimal, int, float, str] = Decimal("0.05")
    tipo_chave: TipoChavePix = field(init=False)
    chave_normalizada: str = field(init=False)

    def __post_init__(self) -> None:
        tipo_detectado, chave_norm = _identificar_e_validar_chave_pix(
            self.chave_pix, self.tipo_chave_esperado
        )
        desconto_pct = _para_decimal(self.percentual_desconto, "percentual_desconto")
        if not (Decimal("0") <= desconto_pct < Decimal("1")):
            raise DadosPagamentoInvalidosError(
                "O percentual de desconto do Pix deve estar entre 0 (inclusive) e 1 (exclusivo)."
            )
        object.__setattr__(self, "tipo_chave", tipo_detectado)
        object.__setattr__(self, "chave_normalizada", chave_norm)
        object.__setattr__(self, "percentual_desconto", desconto_pct)

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.PIX

    def processar(
        self,
        pedido: Pedido,
        data_referencia: Optional[datetime] = None,
    ) -> RegistroPagamento:
        agora = data_referencia or _agora()
        desconto = (pedido.valor_total * self.percentual_desconto).quantize(
            QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
        )
        valor_final = (pedido.valor_total - desconto).quantize(
            QUANTIZE_CENTAVOS, rounding=ROUND_HALF_UP
        )
        if valor_final <= Decimal("0.00"):
            raise DadosPagamentoInvalidosError(
                "O valor final após o desconto Pix deve permanecer positivo."
            )

        codigo_transacao = (
            f"PIX-{agora.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:10].upper()}"
        )
        return RegistroPagamento(
            id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            pedido_id=pedido.id,
            metodo=self.tipo,
            status=StatusPagamento.CONFIRMADO,
            valor_original=pedido.valor_total,
            desconto=desconto,
            juros=Decimal("0.00"),
            valor_final=valor_final,
            data_criacao=agora,
            codigo_transacao=codigo_transacao,
            data_confirmacao=agora,
            detalhes={
                "tipo_chave": self.tipo_chave.value,
                "chave_pix": self.chave_normalizada,
                "percentual_desconto": str(self.percentual_desconto),
            },
        )


@dataclass(frozen=True)
class PagamentoBoleto(MetodoPagamento):
    """Pagamento por Boleto Bancário com compensação assíncrona e validação de vencimento."""

    prazo_dias: int = 3
    codigo_banco: str = "001"
    data_emissao: Optional[date] = None
    data_vencimento: Optional[date] = None

    def __post_init__(self) -> None:
        if (
            not isinstance(self.prazo_dias, int)
            or isinstance(self.prazo_dias, bool)
            or self.prazo_dias < 0
        ):
            raise DadosPagamentoInvalidosError(
                "O prazo em dias do boleto deve ser um inteiro >= 0."
            )
        if not isinstance(self.codigo_banco, str) or not re.fullmatch(
            r"\d{3}", self.codigo_banco.strip()
        ):
            raise DadosPagamentoInvalidosError(
                "O código do banco deve conter exatamente 3 dígitos numéricos."
            )
        if self.data_emissao is not None and not isinstance(self.data_emissao, date):
            raise DadosPagamentoInvalidosError("data_emissao deve ser um objeto date.")
        if self.data_vencimento is not None and not isinstance(
            self.data_vencimento, date
        ):
            raise DadosPagamentoInvalidosError("data_vencimento deve ser um objeto date.")
        if (
            self.data_emissao is not None
            and self.data_vencimento is not None
            and self.data_vencimento < self.data_emissao
        ):
            raise DadosPagamentoInvalidosError(
                "A data de vencimento não pode ser anterior à data de emissão."
            )
        object.__setattr__(self, "codigo_banco", self.codigo_banco.strip())

    @property
    def tipo(self) -> TipoMetodoPagamento:
        return TipoMetodoPagamento.BOLETO

    def processar(
        self,
        pedido: Pedido,
        data_referencia: Optional[datetime] = None,
    ) -> RegistroPagamento:
        agora = data_referencia or _agora()
        emissao = self.data_emissao or agora.date()
        vencimento = self.data_vencimento or (emissao + timedelta(days=self.prazo_dias))
        if vencimento < emissao:
            raise DadosPagamentoInvalidosError(
                "A data de vencimento do boleto não pode ser anterior à emissão."
            )

        nosso_numero = str(int(uuid.uuid4().int % 10**11)).zfill(11)
        codigo_barras, linha_digitavel = _gerar_codigos_boleto(
            codigo_banco=self.codigo_banco,
            valor=pedido.valor_total,
            data_vencimento=vencimento,
            nosso_numero=nosso_numero,
        )

        return RegistroPagamento(
            id=f"PAG-{uuid.uuid4().hex[:10].upper()}",
            pedido_id=pedido.id,
            metodo=self.tipo,
            status=StatusPagamento.PENDENTE,
            valor_original=pedido.valor_total,
            desconto=Decimal("0.00"),
            juros=Decimal("0.00"),
            valor_final=pedido.valor_total,
            data_criacao=agora,
            codigo_transacao=None,
            data_confirmacao=None,
            detalhes={
                "banco": self.codigo_banco,
                "nosso_numero": nosso_numero,
                "codigo_barras": codigo_barras,
                "linha_digitavel": linha_digitavel,
                "data_emissao": emissao.isoformat(),
                "data_vencimento": vencimento.isoformat(),
            },
        )


# ---------------------------------------------------------------------------
# Processador de Pedidos e Pagamentos
# ---------------------------------------------------------------------------


class ProcessadorPedidos:
    """Serviço orquestrador para criação, pagamento, despacho, cancelamento e consulta."""

    def __init__(self) -> None:
        self._pedidos: Dict[str, Pedido] = {}

    def _obter_pedido(self, pedido_id: str) -> Pedido:
        pedido = self._pedidos.get(pedido_id)
        if pedido is None:
            raise PedidoNaoEncontradoError(
                f"Pedido '{pedido_id}' não foi encontrado."
            )
        return pedido

    def criar_pedido(
        self,
        cliente: Union[Cliente, str],
        itens: Sequence[ItemPedido],
        pedido_id: Optional[str] = None,
        observacao: str = "Pedido criado.",
        data_criacao: Optional[datetime] = None,
    ) -> Pedido:
        """Cria e registra um novo pedido no estado CRIADO."""
        cliente_obj = (
            Cliente(nome=cliente) if isinstance(cliente, str) else cliente
        )
        pedido = Pedido(
            cliente=cliente_obj,
            itens=itens,
            pedido_id=pedido_id,
            observacao_criacao=observacao,
            data_criacao=data_criacao,
        )
        if pedido.id in self._pedidos:
            raise ValidacaoPedidoError(
                f"Já existe um pedido cadastrado com o id '{pedido.id}'."
            )
        self._pedidos[pedido.id] = pedido
        return pedido

    def processar_pagamento(
        self,
        pedido_id: str,
        metodo_pagamento: MetodoPagamento,
        data_referencia: Optional[datetime] = None,
    ) -> RegistroPagamento:
        """Inicia ou conclui o pagamento de um pedido conforme o método escolhido."""
        pedido = self._obter_pedido(pedido_id)
        if pedido.estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(
                pedido.estado,
                EstadoPedido.PAGO,
                f"Pedido '{pedido.id}' no estado '{pedido.estado.value}' não pode ser pago.",
            )
        if not isinstance(metodo_pagamento, MetodoPagamento):
            raise DadosPagamentoInvalidosError(
                "Método de pagamento inválido."
            )

        agora = data_referencia or _agora()
        registro = metodo_pagamento.processar(pedido, data_referencia=agora)
        pedido.registrar_pagamento(registro)

        if registro.status == StatusPagamento.CONFIRMADO:
            pedido.transicionar(
                EstadoPedido.PAGO,
                (
                    f"Pagamento confirmado via {registro.metodo.value}. "
                    f"Transação: {registro.codigo_transacao}."
                ),
                data_hora=agora,
            )
        return registro

    def confirmar_compensacao_boleto(
        self,
        pedido_id: str,
        data_compensacao: Optional[date] = None,
        valor_pago: Optional[Union[Decimal, int, float, str]] = None,
        observacao: Optional[str] = None,
    ) -> RegistroPagamento:
        """Liquida um boleto pendente validando vencimento e valor."""
        pedido = self._obter_pedido(pedido_id)
        if pedido.estado != EstadoPedido.CRIADO:
            raise TransicaoEstadoInvalidaError(
                pedido.estado,
                EstadoPedido.PAGO,
                f"Pedido '{pedido.id}' no estado '{pedido.estado.value}' não pode "
                f"ter boleto compensado.",
            )

        pagamento = pedido.pagamento_atual
        if (
            pagamento is None
            or pagamento.metodo != TipoMetodoPagamento.BOLETO
            or pagamento.status != StatusPagamento.PENDENTE
        ):
            raise PagamentoNaoPendenteError(
                f"Pedido '{pedido.id}' não possui boleto pendente para compensação."
            )

        agora = _agora()
        data_efetiva = data_compensacao or agora.date()
        vencimento = date.fromisoformat(pagamento.detalhes["data_vencimento"])
        if data_efetiva > vencimento:
            pagamento.status = StatusPagamento.EXPIRADO
            raise BoletoVencidoError(
                f"Boleto do pedido '{pedido.id}' venceu em {vencimento.isoformat()} "
                f"e não pode ser liquidado em {data_efetiva.isoformat()}."
            )

        if valor_pago is not None:
            valor_pago_dec = _para_valor_monetario(valor_pago, "valor_pago")
            if valor_pago_dec != pagamento.valor_final:
                raise DadosPagamentoInvalidosError(
                    f"Valor pago (R$ {valor_pago_dec:.2f}) diverge do valor do boleto "
                    f"(R$ {pagamento.valor_final:.2f})."
                )

        codigo_transacao = (
            f"BOL-{agora.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8].upper()}"
        )
        pagamento.status = StatusPagamento.CONFIRMADO
        pagamento.codigo_transacao = codigo_transacao
        pagamento.data_confirmacao = agora
        pagamento.detalhes["data_compensacao"] = data_efetiva.isoformat()

        obs = observacao or (
            f"Compensação de boleto confirmada em {data_efetiva.isoformat()}. "
            f"Transação: {codigo_transacao}."
        )
        pedido.transicionar(EstadoPedido.PAGO, obs, data_hora=agora)
        return pagamento

    def despachar_pedido(
        self,
        pedido_id: str,
        codigo_rastreamento: str,
        transportadora: Optional[str] = None,
        observacao: Optional[str] = None,
    ) -> Pedido:
        """Despacha um pedido no estado PAGO registrando código de rastreamento."""
        pedido = self._obter_pedido(pedido_id)
        pedido.registrar_envio(
            codigo_rastreamento=codigo_rastreamento,
            transportadora=transportadora,
            observacao=observacao,
        )
        return pedido

    def cancelar_pedido(
        self,
        pedido_id: str,
        motivo: str = "Cancelamento solicitado pelo cliente.",
    ) -> Pedido:
        """Cancela pedido em CRIADO ou PAGO, acionando estorno se já estiver pago."""
        if not isinstance(motivo, str) or not motivo.strip():
            raise ValidacaoPedidoError("O motivo do cancelamento deve ser informado.")

        pedido = self._obter_pedido(pedido_id)
        motivo_limpo = motivo.strip()
        MaquinaEstadosPedido.validar_transicao(pedido.estado, EstadoPedido.CANCELADO)

        agora = _agora()
        pagamento = pedido.pagamento_atual

        if pedido.estado == EstadoPedido.PAGO:
            if (
                pagamento is None
                or pagamento.status != StatusPagamento.CONFIRMADO
                or not pagamento.codigo_transacao
            ):
                raise PagamentoError(
                    f"Pedido '{pedido.id}' está pago, porém sem transação confirmada para estorno."
                )

            estorno = self._executar_estorno(pagamento, motivo_limpo, agora)
            pagamento.estorno = estorno
            pagamento.status = StatusPagamento.ESTORNADO
            observacao = (
                f"Pedido cancelado com estorno ({estorno.codigo_estorno}) no valor de "
                f"R$ {estorno.valor_estornado:.2f}. Motivo: {motivo_limpo}"
            )
        else:
            if pagamento is not None and pagamento.status == StatusPagamento.PENDENTE:
                pagamento.status = StatusPagamento.CANCELADO
            observacao = f"Pedido cancelado antes do pagamento. Motivo: {motivo_limpo}"

        pedido.transicionar(EstadoPedido.CANCELADO, observacao, data_hora=agora)
        return pedido

    def _executar_estorno(
        self,
        pagamento: RegistroPagamento,
        motivo: str,
        data_hora: datetime,
    ) -> RegistroEstorno:
        """Executa o estorno financeiro referente a um pagamento confirmado."""
        codigo_estorno = f"EST-{uuid.uuid4().hex[:14].upper()}"
        return RegistroEstorno(
            codigo_estorno=codigo_estorno,
            valor_estornado=pagamento.valor_final,
            metodo_original=pagamento.metodo,
            codigo_transacao_original=pagamento.codigo_transacao or "",
            data_hora=data_hora,
            motivo=motivo,
        )

    def consultar_resumo(self, pedido_id: str) -> ResumoPedido:
        """Retorna o resumo completo do pedido com histórico de estados."""
        pedido = self._obter_pedido(pedido_id)
        return pedido.gerar_resumo()

    def listar_pedidos(self) -> Tuple[Pedido, ...]:
        """Retorna todos os pedidos registrados no processador."""
        return tuple(self._pedidos.values())


# ---------------------------------------------------------------------------
# Demonstração e Verificação dos Cenários Funcionais
# ---------------------------------------------------------------------------


def _executar_demonstracao() -> None:
    processador = ProcessadorPedidos()
    data_ref_cartao = datetime(2026, 6, 15, 10, 0, 0).astimezone()

    # 1. Cartão de Crédito sem juros (3x) -> Pagamento -> Envio -> Bloqueio de cancelamento
    cliente_ana = Cliente(
        nome="Ana Paula Souza",
        documento="52998224725",
        email="ana.souza@exemplo.com",
    )
    pedido_cartao = processador.criar_pedido(
        cliente=cliente_ana,
        itens=[
            ItemPedido(produto="Notebook Pro 14", quantidade=1, preco_unitario="3000.00"),
            ItemPedido(produto="Mouse Sem Fio", quantidade=2, preco_unitario="150.00"),
        ],
    )
    assert pedido_cartao.valor_total == Decimal("3300.00")
    assert pedido_cartao.estado == EstadoPedido.CRIADO

    pgto_cartao = processador.processar_pagamento(
        pedido_cartao.id,
        PagamentoCartaoCredito(
            numero_cartao="4111 1111 1111 1111",
            titular="ANA P SOUZA",
            validade="12/2028",
            cvv="123",
            parcelas=3,
        ),
        data_referencia=data_ref_cartao,
    )
    assert pgto_cartao.status == StatusPagamento.CONFIRMADO
    assert pgto_cartao.juros == Decimal("0.00")
    assert pgto_cartao.valor_final == Decimal("3300.00")
    assert pedido_cartao.estado == EstadoPedido.PAGO

    processador.despachar_pedido(
        pedido_cartao.id,
        codigo_rastreamento="BR987654321AA",
        transportadora="Logística Expressa",
    )
    assert pedido_cartao.estado == EstadoPedido.ENVIADO

    try:
        processador.cancelar_pedido(pedido_cartao.id, "Desistência após envio")
        raise AssertionError("Deveria rejeitar cancelamento de pedido enviado.")
    except TransicaoEstadoInvalidaError:
        pass

    # 2. Cartão de Crédito com juros (6x) e validações
    pedido_juros = processador.criar_pedido(
        cliente="Carlos Mendes",
        itens=[ItemPedido(produto="Monitor 4K", quantidade=1, preco_unitario="1200.00")],
    )
    pgto_juros = processador.processar_pagamento(
        pedido_juros.id,
        PagamentoCartaoCredito(
            numero_cartao="4000000000000002",
            titular="CARLOS MENDES",
            validade="08/29",
            cvv="4567",
            parcelas=6,
            parcelas_sem_juros=3,
            taxa_juros_mensal=Decimal("0.02"),
        ),
        data_referencia=data_ref_cartao,
    )
    assert pgto_juros.juros > Decimal("0.00")
    assert pgto_juros.valor_final == pgto_juros.valor_original + pgto_juros.juros

    # Rejeições de cartão: Luhn inválido, cartão vencido, parcela abaixo do mínimo
    for kwargs in (
        {
            "numero_cartao": "4111111111111112",
            "titular": "TESTE",
            "validade": "12/2028",
            "cvv": "123",
        },
        {
            "numero_cartao": "4111111111111111",
            "titular": "TESTE",
            "validade": "12/2028",
            "cvv": "12",
        },
        {
            "numero_cartao": "4111111111111111",
            "titular": "TESTE",
            "validade": "12/2028",
            "cvv": "123",
            "parcelas": 13,
        },
    ):
        try:
            PagamentoCartaoCredito(**kwargs)
            raise AssertionError(f"Deveria rejeitar dados inválidos: {kwargs}")
        except DadosPagamentoInvalidosError:
            pass

    pedido_min = processador.criar_pedido(
        cliente="Teste Mínimo",
        itens=[ItemPedido(produto="Cabo USB-C", quantidade=1, preco_unitario="25.00")],
    )
    try:
        processador.processar_pagamento(
            pedido_min.id,
            PagamentoCartaoCredito(
                numero_cartao="4111111111111111",
                titular="TESTE",
                validade="05/2026",
                cvv="123",
                parcelas=1,
            ),
            data_referencia=data_ref_cartao,
        )
        raise AssertionError("Deveria rejeitar cartão vencido.")
    except DadosPagamentoInvalidosError:
        pass

    try:
        processador.processar_pagamento(
            pedido_min.id,
            PagamentoCartaoCredito(
                numero_cartao="4111111111111111",
                titular="TESTE",
                validade="12/2028",
                cvv="123",
                parcelas=3,
                valor_minimo_parcela=Decimal("10.00"),
            ),
            data_referencia=data_ref_cartao,
        )
        raise AssertionError("Deveria rejeitar parcela abaixo do mínimo.")
    except DadosPagamentoInvalidosError:
        pass

    # 3. Pix (CPF, e-mail, telefone, aleatória) + desconto + cancelamento com estorno
    for chave_valida, tipo_esp in (
        ("529.982.247-25", TipoChavePix.CPF),
        ("pagamentos@loja.com.br", TipoChavePix.EMAIL),
        ("+5511999998888", TipoChavePix.TELEFONE),
        ("550e8400-e29b-41d4-a716-446655440000", TipoChavePix.ALEATORIA),
    ):
        pix_ok = PagamentoPix(chave_pix=chave_valida)
        assert pix_ok.tipo_chave == tipo_esp

    for chave_invalida in ("11111111111", "email-invalido@", "11999998888", "chave-xyz"):
        try:
            PagamentoPix(chave_pix=chave_invalida)
            raise AssertionError(f"Deveria rejeitar chave Pix: {chave_invalida}")
        except DadosPagamentoInvalidosError:
            pass

    pedido_pix = processador.criar_pedido(
        cliente="Beatriz Lima",
        itens=[ItemPedido(produto="Teclado Mecânico", quantidade=1, preco_unitario="400.00")],
    )
    pgto_pix = processador.processar_pagamento(
        pedido_pix.id,
        PagamentoPix(chave_pix="52998224725", percentual_desconto=Decimal("0.05")),
    )
    assert pgto_pix.status == StatusPagamento.CONFIRMADO
    assert pgto_pix.desconto == Decimal("20.00")
    assert pgto_pix.valor_final == Decimal("380.00")
    assert pgto_pix.codigo_transacao is not None
    assert pedido_pix.estado == EstadoPedido.PAGO

    processador.cancelar_pedido(pedido_pix.id, "Cliente solicitou estorno.")
    assert pedido_pix.estado == EstadoPedido.CANCELADO
    assert pgto_pix.status == StatusPagamento.ESTORNADO
    assert pgto_pix.estorno is not None
    assert pgto_pix.estorno.valor_estornado == Decimal("380.00")

    # 4. Boleto pendente -> bloqueio de envio -> compensação -> envio
    pedido_boleto = processador.criar_pedido(
        cliente="Diego Ferreira",
        itens=[ItemPedido(produto="Cadeira Ergonômica", quantidade=1, preco_unitario="950.00")],
    )
    pgto_boleto = processador.processar_pagamento(
        pedido_boleto.id,
        PagamentoBoleto(prazo_dias=3, codigo_banco="341"),
    )
    assert pgto_boleto.status == StatusPagamento.PENDENTE
    assert len(pgto_boleto.detalhes["codigo_barras"]) == 44
    assert len(re.sub(r"\D", "", pgto_boleto.detalhes["linha_digitavel"])) == 47
    assert pedido_boleto.estado == EstadoPedido.CRIADO

    try:
        processador.despachar_pedido(pedido_boleto.id, "BR000000000XX")
        raise AssertionError("Deveria impedir envio de pedido com boleto pendente.")
    except TransicaoEstadoInvalidaError:
        pass

    vencimento_boleto = date.fromisoformat(pgto_boleto.detalhes["data_vencimento"])
    processador.confirmar_compensacao_boleto(
        pedido_boleto.id,
        data_compensacao=vencimento_boleto,
        valor_pago=Decimal("950.00"),
    )
    assert pgto_boleto.status == StatusPagamento.CONFIRMADO
    assert pedido_boleto.estado == EstadoPedido.PAGO
    processador.despachar_pedido(pedido_boleto.id, "BR112233445BB")
    assert pedido_boleto.estado == EstadoPedido.ENVIADO

    # 5. Boleto vencido -> rejeição na liquidação -> cancelamento sem estorno
    pedido_vencido = processador.criar_pedido(
        cliente="Fernanda Costa",
        itens=[ItemPedido(produto="Headset Studio", quantidade=1, preco_unitario="250.00")],
    )
    pgto_vencido = processador.processar_pagamento(
        pedido_vencido.id,
        PagamentoBoleto(prazo_dias=2),
    )
    venc_2 = date.fromisoformat(pgto_vencido.detalhes["data_vencimento"])
    try:
        processador.confirmar_compensacao_boleto(
            pedido_vencido.id,
            data_compensacao=venc_2 + timedelta(days=1),
        )
        raise AssertionError("Deveria rejeitar compensação de boleto vencido.")
    except BoletoVencidoError:
        pass

    assert pgto_vencido.status == StatusPagamento.EXPIRADO
    assert pedido_vencido.estado == EstadoPedido.CRIADO
    processador.cancelar_pedido(pedido_vencido.id, "Boleto expirou.")
    assert pedido_vencido.estado == EstadoPedido.CANCELADO
    assert pgto_vencido.estorno is None

    # Exibição de resumos completos
    print(processador.consultar_resumo(pedido_cartao.id))
    print()
    print(processador.consultar_resumo(pedido_pix.id))
    print()
    print(processador.consultar_resumo(pedido_boleto.id))


if __name__ == "__main__":
    _executar_demonstracao()
