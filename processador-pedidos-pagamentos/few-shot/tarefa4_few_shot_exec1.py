"""Sistema de processamento de pedidos e pagamentos."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
import re
from typing import Any
import uuid


MAX_PARCELAS_CARTAO = 12
PARCELAS_SEM_JUROS_CARTAO = 3
TAXA_JUROS_MENSAL_CARTAO = 0.02
VALOR_MINIMO_PARCELA_CARTAO = 10.0
DESCONTO_PIX = 0.05
PRAZO_VENCIMENTO_BOLETO_DIAS = 3
CODIGO_BANCO_BOLETO = "001"
CODIGO_MOEDA_BOLETO = "9"


class StatusPedido(Enum):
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


class StatusPagamento(Enum):
    """Estados possíveis de um registro de pagamento."""

    PENDENTE = "pendente"
    APROVADO = "aprovado"
    EXPIRADO = "expirado"
    CANCELADO = "cancelado"
    ESTORNADO = "estornado"


TRANSICOES_PERMITIDAS: dict[StatusPedido, set[StatusPedido]] = {
    StatusPedido.CRIADO: {StatusPedido.PAGO, StatusPedido.CANCELADO},
    StatusPedido.PAGO: {StatusPedido.ENVIADO, StatusPedido.CANCELADO},
    StatusPedido.ENVIADO: set(),
    StatusPedido.CANCELADO: set(),
}


class ErroProcessadorPedidos(Exception):
    """Exceção base para erros de regra de negócio do processador."""


class PedidoNaoEncontradoError(ErroProcessadorPedidos):
    """Lançada quando o identificador do pedido não existe no sistema."""


class TransicaoEstadoError(ErroProcessadorPedidos):
    """Lançada quando uma transição de estado do pedido não é permitida."""


class PagamentoError(ErroProcessadorPedidos):
    """Exceção base para falhas no processamento ou confirmação de pagamentos."""


class DadosPagamentoInvalidosError(PagamentoError):
    """Lançada quando os dados informados para o pagamento são inválidos."""


class BoletoVencidoError(PagamentoError):
    """Lançada ao tentar compensar um boleto após a data de vencimento."""


@dataclass(frozen=True)
class ItemPedido:
    """Representa um item individual dentro de um pedido."""

    produto: str
    quantidade: int
    preco_unitario: float

    def __post_init__(self) -> None:
        if not self.produto.strip():
            raise ValueError("O nome do produto é obrigatório.")
        if isinstance(self.quantidade, bool) or self.quantidade <= 0:
            raise ValueError("A quantidade do item deve ser um inteiro positivo.")
        if isinstance(self.preco_unitario, bool) or self.preco_unitario <= 0:
            raise ValueError("O preço unitário do item deve ser positivo.")

    @property
    def subtotal(self) -> float:
        """Calcula o valor total deste item."""
        return round(self.quantidade * self.preco_unitario, 2)


@dataclass(frozen=True)
class DadosPedido:
    """Parâmetros de entrada para criação de um novo pedido."""

    identificador: str
    cliente: str
    itens: list[ItemPedido]
    criado_em: datetime = field(default_factory=datetime.now)


@dataclass(frozen=True)
class TransicaoEstado:
    """Registro imutável de uma mudança de estado no histórico do pedido."""

    estado_anterior: StatusPedido | None
    novo_estado: StatusPedido
    data_hora: datetime
    observacao: str


@dataclass
class RegistroPagamento:
    """Armazena os detalhes financeiros e operacionais de um pagamento."""

    tipo: TipoPagamento
    status: StatusPagamento
    valor_original: float
    valor_final: float
    data_criacao: datetime
    desconto: float = 0.0
    juros: float = 0.0
    parcelas: int = 1
    valor_parcela: float = 0.0
    codigo_transacao: str | None = None
    detalhes_metodo: dict[str, str] = field(default_factory=dict)
    codigo_barras: str | None = None
    linha_digitavel: str | None = None
    data_vencimento: datetime | None = None
    data_confirmacao: datetime | None = None
    valor_estornado: float = 0.0
    codigo_estorno: str | None = None
    data_estorno: datetime | None = None


@dataclass
class Pedido:
    """Representa um pedido com itens, pagamento e máquina de estados."""

    identificador: str
    cliente: str
    itens: list[ItemPedido]
    criado_em: datetime
    status: StatusPedido = StatusPedido.CRIADO
    historico_transicoes: list[TransicaoEstado] = field(default_factory=list)
    pagamento: RegistroPagamento | None = None
    codigo_rastreamento: str | None = None

    @property
    def valor_total(self) -> float:
        """Calcula a soma dos subtotais de todos os itens do pedido."""
        return round(sum(item.subtotal for item in self.itens), 2)

    def transicionar_para(
        self,
        novo_estado: StatusPedido,
        data_hora: datetime,
        observacao: str,
    ) -> None:
        """Valida e executa uma transição de estado no pedido."""
        if novo_estado not in TRANSICOES_PERMITIDAS[self.status]:
            raise TransicaoEstadoError(
                f"Transição inválida de '{self.status.value}' para '{novo_estado.value}'."
            )
        estado_anterior = self.status
        self.status = novo_estado
        self.historico_transicoes.append(
            TransicaoEstado(
                estado_anterior=estado_anterior,
                novo_estado=novo_estado,
                data_hora=data_hora,
                observacao=observacao,
            )
        )


class MetodoPagamento(ABC):
    """Interface base para estratégias de processamento de pagamento."""

    @property
    @abstractmethod
    def tipo(self) -> TipoPagamento:
        """Retorna a categoria do método de pagamento."""

    @abstractmethod
    def executar(self, valor_base: float, referencia: datetime) -> RegistroPagamento:
        """Valida os dados e executa o processamento do pagamento."""


@dataclass(frozen=True)
class PagamentoCartaoCredito(MetodoPagamento):
    """Estratégia de pagamento via cartão de crédito com validação e juros."""

    numero_cartao: str
    validade: str
    cvv: str
    parcelas: int = 1

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.CARTAO_CREDITO

    def executar(self, valor_base: float, referencia: datetime) -> RegistroPagamento:
        """Valida o cartão, calcula parcelamento/juros e aprova o pagamento."""
        numero_limpo = self._validar_numero_cartao()
        self._validar_data_validade(referencia)
        self._validar_cvv()
        self._validar_quantidade_parcelas()

        valor_final, juros = self._calcular_total_e_juros(valor_base)
        valor_parcela = round(valor_final / self.parcelas, 2)

        if self.parcelas > 1 and valor_parcela < VALOR_MINIMO_PARCELA_CARTAO:
            raise DadosPagamentoInvalidosError(
                f"Valor da parcela (R$ {valor_parcela:.2f}) é inferior ao mínimo "
                f"permitido de R$ {VALOR_MINIMO_PARCELA_CARTAO:.2f}."
            )

        codigo_transacao = f"CC-{uuid.uuid4().hex[:12].upper()}"
        return RegistroPagamento(
            tipo=self.tipo,
            status=StatusPagamento.APROVADO,
            valor_original=round(valor_base, 2),
            valor_final=valor_final,
            data_criacao=referencia,
            juros=juros,
            parcelas=self.parcelas,
            valor_parcela=valor_parcela,
            codigo_transacao=codigo_transacao,
            detalhes_metodo={"cartao_mascarado": f"**** **** **** {numero_limpo[-4:]}"},
            data_confirmacao=referencia,
        )

    def _validar_numero_cartao(self) -> str:
        """Normaliza o número do cartão e aplica o algoritmo de Luhn."""
        numero_limpo = re.sub(r"[\s-]", "", self.numero_cartao)
        if not numero_limpo.isdigit() or not (13 <= len(numero_limpo) <= 19):
            raise DadosPagamentoInvalidosError("Número de cartão de crédito inválido.")
        if len(set(numero_limpo)) == 1 or not self._verificar_luhn(numero_limpo):
            raise DadosPagamentoInvalidosError("Dígito verificador do cartão inválido.")
        return numero_limpo

    def _verificar_luhn(self, numero: str) -> bool:
        """Calcula a soma de verificação de Luhn para sequências numéricas."""
        soma = 0
        for indice, caractere in enumerate(reversed(numero)):
            digito = int(caractere)
            if indice % 2 == 1:
                digito *= 2
                if digito > 9:
                    digito -= 9
            soma += digito
        return soma % 10 == 0

    def _validar_data_validade(self, referencia: datetime) -> None:
        """Valida formato MM/AA ou MM/AAAA e verifica se o cartão não venceu."""
        correspondencia = re.fullmatch(
            r"(0[1-9]|1[0-2])/(\d{2}|\d{4})",
            self.validade.strip(),
        )
        if correspondencia is None:
            raise DadosPagamentoInvalidosError(
                "Data de validade inválida. Utilize o formato MM/AA ou MM/AAAA."
            )
        mes = int(correspondencia.group(1))
        ano_texto = correspondencia.group(2)
        ano = 2000 + int(ano_texto) if len(ano_texto) == 2 else int(ano_texto)
        if (ano, mes) < (referencia.year, referencia.month):
            raise DadosPagamentoInvalidosError("Cartão de crédito vencido.")

    def _validar_cvv(self) -> None:
        """Valida o código de segurança de 3 ou 4 dígitos."""
        if not re.fullmatch(r"\d{3,4}", self.cvv.strip()):
            raise DadosPagamentoInvalidosError("CVV inválido.")

    def _validar_quantidade_parcelas(self) -> None:
        """Garante que o parcelamento esteja dentro do limite permitido."""
        if isinstance(self.parcelas, bool) or not (1 <= self.parcelas <= MAX_PARCELAS_CARTAO):
            raise DadosPagamentoInvalidosError(
                f"Quantidade de parcelas deve estar entre 1 e {MAX_PARCELAS_CARTAO}."
            )

    def _calcular_total_e_juros(self, valor_base: float) -> tuple[float, float]:
        """Aplica juros compostos acima do limite de parcelas sem juros."""
        if self.parcelas <= PARCELAS_SEM_JUROS_CARTAO:
            return round(valor_base, 2), 0.0

        fator_juros = (1.0 + TAXA_JUROS_MENSAL_CARTAO) ** self.parcelas
        valor_final = round(valor_base * fator_juros, 2)
        juros = round(valor_final - valor_base, 2)
        return valor_final, juros


@dataclass(frozen=True)
class PagamentoPix(MetodoPagamento):
    """Estratégia de pagamento instantâneo via Pix com desconto à vista."""

    chave_pix: str

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.PIX

    def executar(self, valor_base: float, referencia: datetime) -> RegistroPagamento:
        """Valida a chave Pix, aplica desconto e confirma imediatamente."""
        chave_normalizada, tipo_chave = self._validar_chave_pix()
        desconto = round(valor_base * DESCONTO_PIX, 2)
        valor_final = round(valor_base - desconto, 2)
        codigo_transacao = f"PIX-{uuid.uuid4().hex[:12].upper()}"

        return RegistroPagamento(
            tipo=self.tipo,
            status=StatusPagamento.APROVADO,
            valor_original=round(valor_base, 2),
            valor_final=valor_final,
            data_criacao=referencia,
            desconto=desconto,
            valor_parcela=valor_final,
            codigo_transacao=codigo_transacao,
            detalhes_metodo={
                "tipo_chave": tipo_chave,
                "chave_pix": chave_normalizada,
            },
            data_confirmacao=referencia,
        )

    def _validar_chave_pix(self) -> tuple[str, str]:
        """Valida e identifica o formato da chave Pix (CPF, e-mail, telefone ou aleatória)."""
        chave = self.chave_pix.strip()
        if not chave:
            raise DadosPagamentoInvalidosError("Chave Pix é obrigatória.")

        if re.fullmatch(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", chave):
            return chave.lower(), "email"

        if re.fullmatch(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            chave,
        ):
            return chave.lower(), "aleatoria"

        if re.fullmatch(r"\d{3}\.\d{3}\.\d{3}-\d{2}", chave):
            digitos = re.sub(r"\D", "", chave)
            if len(set(digitos)) == 1:
                raise DadosPagamentoInvalidosError("Chave Pix CPF inválida.")
            return chave, "cpf"

        if re.fullmatch(
            r"\+[1-9]\d{9,14}|(?:\+55\s?)?(?:\(\d{2}\)\s?|\d{2}\s)9?\d{4}-?\d{4}|\d{2}9?\d{4}-\d{4}|\d{10}",
            chave,
        ):
            return chave, "telefone"

        if re.fullmatch(r"\d{11}", chave):
            if len(set(chave)) == 1:
                raise DadosPagamentoInvalidosError("Chave Pix CPF inválida.")
            return chave, "cpf"

        raise DadosPagamentoInvalidosError("Formato de chave Pix inválido.")


@dataclass(frozen=True)
class PagamentoBoleto(MetodoPagamento):
    """Estratégia de pagamento via boleto bancário com compensação posterior."""

    dias_vencimento: int = PRAZO_VENCIMENTO_BOLETO_DIAS

    @property
    def tipo(self) -> TipoPagamento:
        return TipoPagamento.BOLETO

    def executar(self, valor_base: float, referencia: datetime) -> RegistroPagamento:
        """Gera código de barras, linha digitável e deixa pagamento pendente."""
        if isinstance(self.dias_vencimento, bool) or self.dias_vencimento < 1:
            raise DadosPagamentoInvalidosError(
                "O prazo de vencimento do boleto deve ser de pelo menos 1 dia."
            )

        data_vencimento = (referencia + timedelta(days=self.dias_vencimento)).replace(
            hour=23,
            minute=59,
            second=59,
            microsecond=999999,
        )
        codigo_barras, linha_digitavel = self._gerar_dados_boleto(valor_base, data_vencimento)
        valor_arredondado = round(valor_base, 2)

        return RegistroPagamento(
            tipo=self.tipo,
            status=StatusPagamento.PENDENTE,
            valor_original=valor_arredondado,
            valor_final=valor_arredondado,
            data_criacao=referencia,
            valor_parcela=valor_arredondado,
            codigo_barras=codigo_barras,
            linha_digitavel=linha_digitavel,
            data_vencimento=data_vencimento,
        )

    def _gerar_dados_boleto(
        self,
        valor: float,
        data_vencimento: datetime,
    ) -> tuple[str, str]:
        """Gera código de barras de 44 dígitos e linha digitável formatada."""
        fator_vencimento = self._calcular_fator_vencimento(data_vencimento.date())
        centavos = round(valor * 100) % 10_000_000_000
        valor_formatado = f"{centavos:010d}"
        campo_livre = f"{int(uuid.uuid4().hex[:22], 16) % (10**25):025d}"

        sem_dv = (
            f"{CODIGO_BANCO_BOLETO}{CODIGO_MOEDA_BOLETO}"
            f"{fator_vencimento}{valor_formatado}{campo_livre}"
        )
        dv_geral = self._calcular_dv_modulo11(sem_dv)
        codigo_barras = f"{sem_dv[:4]}{dv_geral}{sem_dv[4:]}"
        linha_digitavel = self._formatar_linha_digitavel(codigo_barras)
        return codigo_barras, linha_digitavel

    def _calcular_fator_vencimento(self, vencimento: date) -> str:
        """Calcula o fator numérico de vencimento conforme padrão FEBRABAN."""
        dias = max(0, (vencimento - date(1997, 10, 7)).days)
        while dias >= 10000:
            dias -= 9000
        return f"{dias:04d}"

    def _formatar_linha_digitavel(self, codigo_barras: str) -> str:
        """Converte o código de barras de 44 dígitos em linha digitável."""
        bloco_1 = codigo_barras[0:4] + codigo_barras[19:24]
        campo_1 = bloco_1 + self._calcular_dv_modulo10(bloco_1)

        bloco_2 = codigo_barras[24:34]
        campo_2 = bloco_2 + self._calcular_dv_modulo10(bloco_2)

        bloco_3 = codigo_barras[34:44]
        campo_3 = bloco_3 + self._calcular_dv_modulo10(bloco_3)

        campo_4 = codigo_barras[4]
        campo_5 = codigo_barras[5:19]

        return (
            f"{campo_1[:5]}.{campo_1[5:]} "
            f"{campo_2[:5]}.{campo_2[5:]} "
            f"{campo_3[:5]}.{campo_3[5:]} "
            f"{campo_4} {campo_5}"
        )

    def _calcular_dv_modulo10(self, sequencia: str) -> str:
        """Calcula dígito verificador módulo 10 para campos da linha digitável."""
        soma = 0
        for indice, caractere in enumerate(reversed(sequencia)):
            produto = int(caractere) * (2 if indice % 2 == 0 else 1)
            if produto >= 10:
                produto = (produto // 10) + (produto % 10)
            soma += produto
        return str((10 - (soma % 10)) % 10)

    def _calcular_dv_modulo11(self, sequencia: str) -> str:
        """Calcula dígito verificador geral módulo 11 para código de barras."""
        soma = 0
        peso = 2
        for caractere in reversed(sequencia):
            soma += int(caractere) * peso
            peso = 2 if peso == 9 else peso + 1
        dv = 11 - (soma % 11)
        if dv in {0, 10, 11}:
            return "1"
        return str(dv)


class ProcessadorPedidos:
    """Gerencia o ciclo de vida, pagamentos, despachos e cancelamentos de pedidos."""

    def __init__(self) -> None:
        self._pedidos: dict[str, Pedido] = {}

    def criar_pedido(self, dados: DadosPedido) -> Pedido:
        """Cria e registra um novo pedido validando seus dados essenciais."""
        identificador = dados.identificador.strip()
        if not identificador:
            raise ValueError("O identificador do pedido é obrigatório.")
        if identificador in self._pedidos:
            raise ValueError(f"Pedido {identificador} já existe.")
        if not dados.cliente.strip():
            raise ValueError("O nome do cliente é obrigatório.")
        if not dados.itens:
            raise ValueError("O pedido deve possuir ao menos um item.")

        pedido = Pedido(
            identificador=identificador,
            cliente=dados.cliente.strip(),
            itens=list(dados.itens),
            criado_em=dados.criado_em,
            historico_transicoes=[
                TransicaoEstado(
                    estado_anterior=None,
                    novo_estado=StatusPedido.CRIADO,
                    data_hora=dados.criado_em,
                    observacao="Pedido criado.",
                )
            ],
        )
        self._pedidos[identificador] = pedido
        return pedido

    def obter_pedido(self, identificador: str) -> Pedido:
        """Retorna um pedido registrado pelo identificador."""
        return self._buscar_pedido(identificador)

    def processar_pagamento(
        self,
        identificador_pedido: str,
        metodo: MetodoPagamento,
        momento: datetime | None = None,
    ) -> RegistroPagamento:
        """Inicia ou aprova o pagamento de um pedido conforme o método escolhido."""
        pedido = self._buscar_pedido(identificador_pedido)
        self._validar_transicao_possivel(pedido, StatusPedido.PAGO)

        if pedido.pagamento is not None and pedido.pagamento.status in {
            StatusPagamento.PENDENTE,
            StatusPagamento.APROVADO,
        }:
            raise PagamentoError("Pedido já possui um pagamento pendente ou aprovado.")

        instante = self._resolver_momento(pedido, momento)
        registro = metodo.executar(pedido.valor_total, instante)
        pedido.pagamento = registro

        if registro.status == StatusPagamento.APROVADO:
            observacao = self._montar_observacao_pagamento(registro)
            pedido.transicionar_para(StatusPedido.PAGO, instante, observacao)

        return registro

    def confirmar_compensacao_boleto(
        self,
        identificador_pedido: str,
        data_compensacao: datetime | None = None,
    ) -> RegistroPagamento:
        """Liquida um boleto pendente dentro do prazo e marca o pedido como pago."""
        pedido = self._buscar_pedido(identificador_pedido)
        self._validar_transicao_possivel(pedido, StatusPedido.PAGO)

        pagamento = pedido.pagamento
        if (
            pagamento is None
            or pagamento.tipo != TipoPagamento.BOLETO
            or pagamento.status != StatusPagamento.PENDENTE
        ):
            raise PagamentoError("Não há boleto pendente para compensação neste pedido.")

        instante = (
            max(datetime.now(), pagamento.data_criacao)
            if data_compensacao is None
            else data_compensacao
        )
        if instante < pagamento.data_criacao:
            raise ValueError(
                "A data de compensação não pode ser anterior à emissão do boleto."
            )

        if pagamento.data_vencimento is not None and instante > pagamento.data_vencimento:
            pagamento.status = StatusPagamento.EXPIRADO
            raise BoletoVencidoError(
                f"Boleto vencido em {pagamento.data_vencimento.isoformat()}."
            )

        pagamento.status = StatusPagamento.APROVADO
        pagamento.data_confirmacao = instante
        pagamento.codigo_transacao = f"BOL-{uuid.uuid4().hex[:12].upper()}"
        pedido.transicionar_para(
            StatusPedido.PAGO,
            instante,
            f"Compensação de boleto confirmada (transação {pagamento.codigo_transacao}).",
        )
        return pagamento

    def despachar_pedido(
        self,
        identificador_pedido: str,
        codigo_rastreamento: str,
        momento: datetime | None = None,
    ) -> Pedido:
        """Registra o envio de um pedido pago com seu código de rastreamento."""
        pedido = self._buscar_pedido(identificador_pedido)
        self._validar_transicao_possivel(pedido, StatusPedido.ENVIADO)

        rastreio_limpo = codigo_rastreamento.strip()
        if not rastreio_limpo:
            raise ValueError("O código de rastreamento é obrigatório.")

        instante = self._resolver_momento(pedido, momento)
        pedido.codigo_rastreamento = rastreio_limpo
        pedido.transicionar_para(
            StatusPedido.ENVIADO,
            instante,
            f"Pedido despachado com rastreamento {rastreio_limpo}.",
        )
        return pedido

    def cancelar_pedido(
        self,
        identificador_pedido: str,
        motivo: str = "Cancelamento solicitado.",
        momento: datetime | None = None,
    ) -> Pedido:
        """Cancela um pedido e executa estorno caso o pagamento já esteja aprovado."""
        pedido = self._buscar_pedido(identificador_pedido)
        self._validar_transicao_possivel(pedido, StatusPedido.CANCELADO)

        instante = self._resolver_momento(pedido, momento)
        motivo_limpo = motivo.strip() or "Cancelamento solicitado."

        if pedido.status == StatusPedido.PAGO:
            observacao = self._processar_estorno(pedido, instante, motivo_limpo)
        else:
            if (
                pedido.pagamento is not None
                and pedido.pagamento.status == StatusPagamento.PENDENTE
            ):
                pedido.pagamento.status = StatusPagamento.CANCELADO
            observacao = f"Pedido cancelado. Motivo: {motivo_limpo}"

        pedido.transicionar_para(StatusPedido.CANCELADO, instante, observacao)
        return pedido

    def consultar_resumo_pedido(self, identificador_pedido: str) -> dict[str, Any]:
        """Retorna o resumo consolidado do pedido com itens, pagamento e histórico."""
        pedido = self._buscar_pedido(identificador_pedido)
        return {
            "identificador": pedido.identificador,
            "cliente": pedido.cliente,
            "status": pedido.status.value,
            "criado_em": pedido.criado_em.isoformat(),
            "valor_total": pedido.valor_total,
            "codigo_rastreamento": pedido.codigo_rastreamento,
            "itens": [
                {
                    "produto": item.produto,
                    "quantidade": item.quantidade,
                    "preco_unitario": item.preco_unitario,
                    "subtotal": item.subtotal,
                }
                for item in pedido.itens
            ],
            "pagamento": self._serializar_pagamento(pedido.pagamento),
            "historico_transicoes": [
                {
                    "estado_anterior": (
                        transicao.estado_anterior.value
                        if transicao.estado_anterior is not None
                        else None
                    ),
                    "novo_estado": transicao.novo_estado.value,
                    "data_hora": transicao.data_hora.isoformat(),
                    "observacao": transicao.observacao,
                }
                for transicao in pedido.historico_transicoes
            ],
        }

    def _buscar_pedido(self, identificador: str) -> Pedido:
        """Retorna o pedido correspondente ou lança PedidoNaoEncontradoError."""
        chave = identificador.strip()
        pedido = self._pedidos.get(chave)
        if pedido is None:
            raise PedidoNaoEncontradoError(f"Pedido {identificador} não encontrado.")
        return pedido

    def _validar_transicao_possivel(
        self,
        pedido: Pedido,
        destino: StatusPedido,
    ) -> None:
        """Garante antecipadamente que o pedido aceita a transição desejada."""
        if destino not in TRANSICOES_PERMITIDAS[pedido.status]:
            raise TransicaoEstadoError(
                f"Operação não permitida: transição inválida de '{pedido.status.value}' "
                f"para '{destino.value}'."
            )

    def _resolver_momento(self, pedido: Pedido, momento: datetime | None) -> datetime:
        """Define o timestamp da operação garantindo coerência cronológica."""
        ultima_data = (
            pedido.historico_transicoes[-1].data_hora
            if pedido.historico_transicoes
            else pedido.criado_em
        )
        if momento is None:
            return max(datetime.now(), ultima_data)
        if momento < pedido.criado_em:
            raise ValueError(
                "A data/hora da operação não pode ser anterior à criação do pedido."
            )
        return momento

    def _montar_observacao_pagamento(self, pagamento: RegistroPagamento) -> str:
        """Gera descrição legível para o histórico após aprovação do pagamento."""
        if pagamento.tipo == TipoPagamento.CARTAO_CREDITO:
            return (
                f"Pagamento aprovado via cartão de crédito em {pagamento.parcelas}x "
                f"(transação {pagamento.codigo_transacao})."
            )
        return (
            f"Pagamento instantâneo aprovado via Pix com desconto de "
            f"R$ {pagamento.desconto:.2f} (transação {pagamento.codigo_transacao})."
        )

    def _processar_estorno(
        self,
        pedido: Pedido,
        momento: datetime,
        motivo: str,
    ) -> str:
        """Executa o estorno financeiro de um pedido pago antes do cancelamento."""
        pagamento = pedido.pagamento
        if pagamento is None:
            return f"Pedido pago cancelado sem registro de pagamento. Motivo: {motivo}"

        codigo_estorno = f"EST-{uuid.uuid4().hex[:12].upper()}"
        pagamento.status = StatusPagamento.ESTORNADO
        pagamento.valor_estornado = pagamento.valor_final
        pagamento.data_estorno = momento
        pagamento.codigo_estorno = codigo_estorno
        return (
            f"Pedido cancelado com estorno de R$ {pagamento.valor_estornado:.2f} "
            f"(código {codigo_estorno}). Motivo: {motivo}"
        )

    def _serializar_pagamento(
        self,
        pagamento: RegistroPagamento | None,
    ) -> dict[str, Any] | None:
        """Converte os dados de pagamento para representação em dicionário."""
        if pagamento is None:
            return None

        return {
            "tipo": pagamento.tipo.value,
            "status": pagamento.status.value,
            "valor_original": pagamento.valor_original,
            "valor_final": pagamento.valor_final,
            "desconto": pagamento.desconto,
            "juros": pagamento.juros,
            "parcelas": pagamento.parcelas,
            "valor_parcela": pagamento.valor_parcela,
            "codigo_transacao": pagamento.codigo_transacao,
            "detalhes_metodo": dict(pagamento.detalhes_metodo),
            "codigo_barras": pagamento.codigo_barras,
            "linha_digitavel": pagamento.linha_digitavel,
            "data_criacao": pagamento.data_criacao.isoformat(),
            "data_vencimento": (
                pagamento.data_vencimento.isoformat()
                if pagamento.data_vencimento is not None
                else None
            ),
            "data_confirmacao": (
                pagamento.data_confirmacao.isoformat()
                if pagamento.data_confirmacao is not None
                else None
            ),
            "valor_estornado": pagamento.valor_estornado,
            "codigo_estorno": pagamento.codigo_estorno,
            "data_estorno": (
                pagamento.data_estorno.isoformat()
                if pagamento.data_estorno is not None
                else None
            ),
        }
