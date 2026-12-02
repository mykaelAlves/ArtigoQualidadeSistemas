"""Sistema de carrinho de compras com cupons, frete e impostos por categoria."""

from dataclasses import dataclass
from enum import Enum
import math


VALOR_MINIMO_FRETE_GRATIS_PADRAO = 200.0
FAIXAS_PESO_FRETE: tuple[tuple[float, float], ...] = (
    (1.0, 12.0),
    (5.0, 22.0),
    (10.0, 35.0),
)
PESO_LIMITE_FAIXA_BASE = 10.0
FRETE_BASE_ACIMA_LIMITE = 35.0
FRETE_ADICIONAL_POR_KG = 4.0
MULTIPLICADOR_FRETE_EXPRESSO = 1.8


class CategoriaProduto(Enum):
    """Categorias de produtos suportadas pelo sistema."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(Enum):
    """Modalidades de cálculo de desconto de cupom."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class ModalidadeFrete(Enum):
    """Opções de entrega disponíveis para o pedido."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"


ALIQUOTAS_IMPOSTO: dict[CategoriaProduto, float] = {
    CategoriaProduto.ALIMENTOS: 0.05,
    CategoriaProduto.ELETRONICOS: 0.15,
    CategoriaProduto.VESTUARIO: 0.12,
    CategoriaProduto.LIVROS: 0.0,
}


class ErroCarrinho(Exception):
    """Exceção base para erros de regra de negócio do carrinho."""


class ItemNaoEncontradoError(ErroCarrinho):
    """Lançada quando o item solicitado não existe no carrinho."""


class CupomInvalidoError(ErroCarrinho):
    """Lançada quando o cupom é inválido, duplicado ou não elegível."""


class ConflitoCupomError(ErroCarrinho):
    """Lançada ao tentar combinar cupons exclusivos com outros cupons."""


def _validar_texto_obrigatorio(valor: str, campo: str) -> str:
    """Valida que o campo textual não é vazio e remove espaços extremos."""
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"O campo '{campo}' é obrigatório.")
    return valor.strip()


def _validar_numero_nao_negativo(valor: float, campo: str) -> float:
    """Valida um valor numérico finito maior ou igual a zero."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ValueError(f"O campo '{campo}' deve ser um número válido.")
    numero = float(valor)
    if not math.isfinite(numero) or numero < 0.0:
        raise ValueError(f"O campo '{campo}' não pode ser negativo.")
    return 0.0 if numero == 0.0 else numero


def _validar_numero_positivo(valor: float, campo: str) -> float:
    """Valida um valor numérico finito estritamente positivo."""
    numero = _validar_numero_nao_negativo(valor, campo)
    if numero <= 0.0:
        raise ValueError(f"O campo '{campo}' deve ser maior que zero.")
    return numero


def _validar_inteiro_positivo(valor: int, campo: str) -> int:
    """Valida que o valor seja um inteiro estritamente positivo."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ValueError(f"O campo '{campo}' deve ser um inteiro positivo.")
    return valor


@dataclass(frozen=True)
class Produto:
    """Representa um produto disponível para inclusão no carrinho."""

    identificador: str
    nome: str
    preco_unitario: float
    categoria: CategoriaProduto
    peso_kg: float

    def __post_init__(self) -> None:
        identificador_limpo = _validar_texto_obrigatorio(
            self.identificador, "identificador"
        )
        nome_limpo = _validar_texto_obrigatorio(self.nome, "nome")
        preco = _validar_numero_nao_negativo(self.preco_unitario, "preco_unitario")
        peso = _validar_numero_nao_negativo(self.peso_kg, "peso_kg")
        if not isinstance(self.categoria, CategoriaProduto):
            raise ValueError("Categoria de produto inválida.")

        object.__setattr__(self, "identificador", identificador_limpo)
        object.__setattr__(self, "nome", nome_limpo)
        object.__setattr__(self, "preco_unitario", preco)
        object.__setattr__(self, "peso_kg", peso)


@dataclass
class ItemCarrinho:
    """Representa um item e sua quantidade dentro do carrinho."""

    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValueError("Produto inválido.")
        self.quantidade = _validar_inteiro_positivo(self.quantidade, "quantidade")

    @property
    def subtotal_bruto(self) -> float:
        """Retorna o valor bruto total do item."""
        return round(self.produto.preco_unitario * self.quantidade, 2) + 0.0

    @property
    def peso_total_kg(self) -> float:
        """Retorna o peso total do item em quilogramas."""
        return round(self.produto.peso_kg * self.quantidade, 6) + 0.0


@dataclass(frozen=True)
class Cupom:
    """Modela um cupom de desconto percentual ou fixo com regras de aplicação."""

    codigo: str
    tipo: TipoDesconto
    valor: float
    exclusivo: bool = False
    valor_minimo_compra: float = 0.0
    categoria_elegivel: CategoriaProduto | None = None

    def __post_init__(self) -> None:
        codigo_normalizado = _validar_texto_obrigatorio(self.codigo, "codigo").upper()
        if not isinstance(self.tipo, TipoDesconto):
            raise ValueError("Tipo de desconto inválido.")
        valor_validado = _validar_numero_positivo(self.valor, "valor")
        if self.tipo == TipoDesconto.PERCENTUAL and valor_validado > 100.0:
            raise ValueError("Desconto percentual não pode exceder 100%.")
        if not isinstance(self.exclusivo, bool):
            raise ValueError("O campo 'exclusivo' deve ser booleano.")
        valor_minimo = _validar_numero_nao_negativo(
            self.valor_minimo_compra, "valor_minimo_compra"
        )
        if (
            self.categoria_elegivel is not None
            and not isinstance(self.categoria_elegivel, CategoriaProduto)
        ):
            raise ValueError("Categoria elegível inválida.")

        object.__setattr__(self, "codigo", codigo_normalizado)
        object.__setattr__(self, "valor", valor_validado)
        object.__setattr__(self, "valor_minimo_compra", valor_minimo)

    @property
    def cumulativo(self) -> bool:
        """Indica se o cupom pode ser combinado com outros cupons cumulativos."""
        return not self.exclusivo


@dataclass(frozen=True)
class ResumoItem:
    """Representação consolidada de um item no resumo da compra."""

    identificador: str
    nome: str
    categoria: CategoriaProduto
    quantidade: int
    preco_unitario: float
    peso_total_kg: float
    subtotal_bruto: float


@dataclass(frozen=True)
class DescontoAplicado:
    """Detalhamento de um cupom aplicado no cálculo da compra."""

    codigo: str
    tipo: TipoDesconto
    exclusivo: bool
    categoria_elegivel: CategoriaProduto | None
    valor_desconto: float


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo estruturado contendo todos os valores consolidados da compra."""

    itens: list[ResumoItem]
    subtotal_bruto: float
    descontos_aplicados: list[DescontoAplicado]
    total_descontos: float
    subtotal_liquido: float
    impostos_por_categoria: dict[CategoriaProduto, float]
    total_impostos: float
    modalidade_frete: ModalidadeFrete
    frete: float
    total_final: float


class CarrinhoCompras:
    """Gerencia itens, cupons, cálculo de frete, impostos e resumo da compra."""

    def __init__(
        self,
        valor_minimo_frete_gratis: float = VALOR_MINIMO_FRETE_GRATIS_PADRAO,
        aliquotas_imposto: dict[CategoriaProduto, float] | None = None,
    ) -> None:
        self._valor_minimo_frete_gratis = _validar_numero_nao_negativo(
            valor_minimo_frete_gratis, "valor_minimo_frete_gratis"
        )
        self._aliquotas_imposto = self._preparar_aliquotas(aliquotas_imposto)
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: dict[str, Cupom] = {}
        self._modalidade_frete: ModalidadeFrete = ModalidadeFrete.PADRAO

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        """Adiciona um produto ao carrinho ou incrementa sua quantidade."""
        if not isinstance(produto, Produto):
            raise ValueError("Produto inválido.")
        qtd_validada = _validar_inteiro_positivo(quantidade, "quantidade")

        existente = self._itens.get(produto.identificador)
        if existente is not None:
            if existente.produto != produto:
                raise ValueError(
                    f"Já existe um produto distinto com identificador '{produto.identificador}'."
                )
            existente.quantidade += qtd_validada
            return existente

        novo_item = ItemCarrinho(produto=produto, quantidade=qtd_validada)
        self._itens[produto.identificador] = novo_item
        return novo_item

    def atualizar_quantidade(self, produto_id: str, quantidade: int) -> ItemCarrinho:
        """Atualiza a quantidade de um item já presente no carrinho."""
        identificador = _validar_texto_obrigatorio(produto_id, "produto_id")
        qtd_validada = _validar_inteiro_positivo(quantidade, "quantidade")
        item = self._obter_item(identificador)
        item.quantidade = qtd_validada
        return item

    def remover_item(self, produto_id: str) -> ItemCarrinho:
        """Remove um item do carrinho pelo identificador do produto."""
        identificador = _validar_texto_obrigatorio(produto_id, "produto_id")
        item = self._obter_item(identificador)
        del self._itens[identificador]
        return item

    def listar_itens(self) -> list[ItemCarrinho]:
        """Retorna a lista atual de itens no carrinho."""
        return list(self._itens.values())

    def aplicar_cupom(self, cupom: Cupom) -> Cupom:
        """Aplica um cupom validando duplicidade, conflitos e elegibilidade."""
        if not isinstance(cupom, Cupom):
            raise ValueError("Cupom inválido.")
        if cupom.codigo in self._cupons:
            raise CupomInvalidoError(f"Cupom '{cupom.codigo}' já foi aplicado.")

        self._validar_conflito_cupons(cupom)
        self._validar_elegibilidade_cupom(cupom)

        self._cupons[cupom.codigo] = cupom
        return cupom

    def remover_cupom(self, codigo: str) -> Cupom:
        """Remove um cupom previamente aplicado pelo seu código."""
        codigo_normalizado = _validar_texto_obrigatorio(codigo, "codigo").upper()
        cupom = self._cupons.get(codigo_normalizado)
        if cupom is None:
            raise CupomInvalidoError(
                f"Cupom '{codigo_normalizado}' não está aplicado."
            )
        del self._cupons[codigo_normalizado]
        return cupom

    def listar_cupons(self) -> list[Cupom]:
        """Retorna os cupons atualmente associados ao carrinho."""
        return list(self._cupons.values())

    def definir_modalidade_frete(self, modalidade: ModalidadeFrete) -> None:
        """Define a modalidade padrão de frete utilizada pelo carrinho."""
        if not isinstance(modalidade, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        self._modalidade_frete = modalidade

    def calcular_subtotal_bruto(self) -> float:
        """Calcula o subtotal bruto de todos os itens presentes no carrinho."""
        bruto_por_categoria = self._agrupar_bruto_por_categoria()
        return round(sum(bruto_por_categoria.values()), 2) + 0.0

    def calcular_peso_total(self) -> float:
        """Calcula o peso total dos itens do carrinho em quilogramas."""
        peso = sum(
            item.produto.peso_kg * item.quantidade for item in self._itens.values()
        )
        return round(peso, 6) + 0.0

    def calcular_impostos_por_categoria(self) -> dict[CategoriaProduto, float]:
        """Calcula os impostos discriminados por categoria após descontos."""
        _, _, restantes = self._calcular_detalhes_descontos()
        return self._calcular_impostos(restantes)

    def calcular_frete(self, modalidade: ModalidadeFrete | None = None) -> float:
        """Calcula o frete considerando peso, modalidade e valor líquido."""
        modalidade_escolhida = (
            modalidade if modalidade is not None else self._modalidade_frete
        )
        if not isinstance(modalidade_escolhida, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")

        subtotal_bruto = self.calcular_subtotal_bruto()
        _, total_descontos, _ = self._calcular_detalhes_descontos()
        subtotal_liquido = round(max(0.0, subtotal_bruto - total_descontos), 2) + 0.0

        return self._calcular_valor_frete(
            peso_total=self.calcular_peso_total(),
            valor_liquido=subtotal_liquido,
            modalidade=modalidade_escolhida,
        )

    def gerar_resumo(
        self, modalidade_frete: ModalidadeFrete | None = None
    ) -> ResumoCompra:
        """Gera o resumo completo e estruturado da compra atual."""
        modalidade_escolhida = (
            modalidade_frete if modalidade_frete is not None else self._modalidade_frete
        )
        if not isinstance(modalidade_escolhida, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")

        itens_resumo = [
            ResumoItem(
                identificador=item.produto.identificador,
                nome=item.produto.nome,
                categoria=item.produto.categoria,
                quantidade=item.quantidade,
                preco_unitario=item.produto.preco_unitario,
                peso_total_kg=item.peso_total_kg,
                subtotal_bruto=item.subtotal_bruto,
            )
            for item in self._itens.values()
        ]

        subtotal_bruto = self.calcular_subtotal_bruto()
        descontos_aplicados, total_descontos, restantes = (
            self._calcular_detalhes_descontos()
        )
        subtotal_liquido = round(max(0.0, subtotal_bruto - total_descontos), 2) + 0.0

        impostos_por_categoria = self._calcular_impostos(restantes)
        total_impostos = round(sum(impostos_por_categoria.values()), 2) + 0.0

        frete = self._calcular_valor_frete(
            peso_total=self.calcular_peso_total(),
            valor_liquido=subtotal_liquido,
            modalidade=modalidade_escolhida,
        )
        total_final = round(subtotal_liquido + total_impostos + frete, 2) + 0.0

        return ResumoCompra(
            itens=itens_resumo,
            subtotal_bruto=subtotal_bruto,
            descontos_aplicados=descontos_aplicados,
            total_descontos=total_descontos,
            subtotal_liquido=subtotal_liquido,
            impostos_por_categoria=impostos_por_categoria,
            total_impostos=total_impostos,
            modalidade_frete=modalidade_escolhida,
            frete=frete,
            total_final=total_final,
        )

    def _preparar_aliquotas(
        self, customizadas: dict[CategoriaProduto, float] | None
    ) -> dict[CategoriaProduto, float]:
        """Valida e monta a tabela de alíquotas por categoria."""
        aliquotas = dict(ALIQUOTAS_IMPOSTO)
        if customizadas is None:
            return aliquotas
        if not isinstance(customizadas, dict):
            raise ValueError("As alíquotas devem ser fornecidas em um dicionário.")
        for categoria, taxa in customizadas.items():
            if not isinstance(categoria, CategoriaProduto):
                raise ValueError("Categoria inválida na tabela de alíquotas.")
            aliquotas[categoria] = _validar_numero_nao_negativo(
                taxa, f"aliquota_{categoria.value}"
            )
        return aliquotas

    def _obter_item(self, produto_id: str) -> ItemCarrinho:
        """Retorna um item pelo identificador do produto ou lança exceção."""
        item = self._itens.get(produto_id)
        if item is None:
            raise ItemNaoEncontradoError(
                f"Produto '{produto_id}' não encontrado no carrinho."
            )
        return item

    def _possui_categoria(self, categoria: CategoriaProduto) -> bool:
        """Verifica se existe ao menos um item da categoria informada."""
        return any(
            item.produto.categoria == categoria for item in self._itens.values()
        )

    def _validar_conflito_cupons(self, novo_cupom: Cupom) -> None:
        """Garante que cupons exclusivos não sejam combinados com outros."""
        if not self._cupons:
            return
        if novo_cupom.exclusivo:
            raise ConflitoCupomError(
                f"O cupom exclusivo '{novo_cupom.codigo}' não pode ser combinado com outros cupons."
            )
        if any(cupom.exclusivo for cupom in self._cupons.values()):
            raise ConflitoCupomError(
                "Já existe um cupom exclusivo aplicado no carrinho."
            )

    def _validar_elegibilidade_cupom(self, cupom: Cupom) -> None:
        """Valida regras de valor mínimo de compra e categoria elegível."""
        subtotal = self.calcular_subtotal_bruto()
        if subtotal < cupom.valor_minimo_compra:
            raise CupomInvalidoError(
                f"Subtotal ({subtotal:.2f}) abaixo do mínimo exigido "
                f"({cupom.valor_minimo_compra:.2f}) pelo cupom '{cupom.codigo}'."
            )
        if cupom.categoria_elegivel is not None and not self._possui_categoria(
            cupom.categoria_elegivel
        ):
            raise CupomInvalidoError(
                f"O cupom '{cupom.codigo}' exige produtos da categoria "
                f"'{cupom.categoria_elegivel.value}'."
            )

    def _agrupar_bruto_por_categoria(self) -> dict[CategoriaProduto, float]:
        """Calcula o subtotal bruto acumulado por categoria de produto."""
        totais = {categoria: 0.0 for categoria in CategoriaProduto}
        for item in self._itens.values():
            totais[item.produto.categoria] += (
                item.produto.preco_unitario * item.quantidade
            )
        return {cat: round(valor, 2) + 0.0 for cat, valor in totais.items()}

    def _cupom_elegivel(
        self,
        cupom: Cupom,
        subtotal_bruto: float,
        bruto_por_categoria: dict[CategoriaProduto, float],
    ) -> bool:
        """Verifica se o cupom permanece elegível para o estado atual do carrinho."""
        if subtotal_bruto <= 0.0 or subtotal_bruto < cupom.valor_minimo_compra:
            return False
        if cupom.categoria_elegivel is not None:
            return bruto_por_categoria.get(cupom.categoria_elegivel, 0.0) > 0.0
        return True

    def _calcular_desconto_nominal(self, cupom: Cupom, base: float) -> float:
        """Calcula o valor nominal do cupom sobre a base elegível."""
        if cupom.tipo == TipoDesconto.PERCENTUAL:
            return round(base * (cupom.valor / 100.0), 2) + 0.0
        return round(cupom.valor, 2) + 0.0

    def _distribuir_desconto_global(
        self,
        valor_desconto: float,
        bruto_por_categoria: dict[CategoriaProduto, float],
        restante_por_categoria: dict[CategoriaProduto, float],
    ) -> float:
        """Distribui um desconto global proporcionalmente às categorias com saldo."""
        saldo_total = round(sum(restante_por_categoria.values()), 2)
        if valor_desconto <= 0.0 or saldo_total <= 0.0:
            return 0.0

        desconto_efetivo = round(min(valor_desconto, saldo_total), 2) + 0.0
        restante_a_alocar = desconto_efetivo

        while restante_a_alocar > 1e-9:
            elegiveis = [
                cat for cat, saldo in restante_por_categoria.items() if saldo > 1e-9
            ]
            soma_pesos = sum(bruto_por_categoria[cat] for cat in elegiveis)
            if not elegiveis or soma_pesos <= 1e-9:
                break

            alocado_na_rodada = 0.0
            for categoria in elegiveis:
                proporcao = bruto_por_categoria[categoria] / soma_pesos
                parcela = restante_a_alocar * proporcao
                aplicado = min(parcela, restante_por_categoria[categoria])
                restante_por_categoria[categoria] = max(
                    0.0, restante_por_categoria[categoria] - aplicado
                )
                alocado_na_rodada += aplicado

            if alocado_na_rodada <= 1e-9:
                break
            restante_a_alocar = max(0.0, restante_a_alocar - alocado_na_rodada)

        return desconto_efetivo

    def _calcular_detalhes_descontos(
        self,
    ) -> tuple[list[DescontoAplicado], float, dict[CategoriaProduto, float]]:
        """Calcula os descontos discriminados e o saldo líquido por categoria."""
        bruto_por_categoria = self._agrupar_bruto_por_categoria()
        restante_por_categoria = dict(bruto_por_categoria)
        subtotal_bruto = round(sum(bruto_por_categoria.values()), 2) + 0.0

        cupons_elegiveis = [
            cupom
            for cupom in self._cupons.values()
            if self._cupom_elegivel(cupom, subtotal_bruto, bruto_por_categoria)
        ]

        # Reserva descontos de categoria antes dos globais para não reduzir
        # indevidamente o teto disponível para cupons específicos.
        cupons_categoria = [
            c for c in cupons_elegiveis if c.categoria_elegivel is not None
        ]
        cupons_globais = [
            c for c in cupons_elegiveis if c.categoria_elegivel is None
        ]

        valor_por_codigo: dict[str, float] = {}

        for cupom in cupons_categoria:
            categoria = cupom.categoria_elegivel
            if categoria is None:
                continue
            nominal = self._calcular_desconto_nominal(
                cupom, bruto_por_categoria[categoria]
            )
            saldo_disponivel = round(restante_por_categoria[categoria], 2)
            aplicado = round(min(nominal, saldo_disponivel), 2) + 0.0
            restante_por_categoria[categoria] = max(
                0.0, restante_por_categoria[categoria] - aplicado
            )
            valor_por_codigo[cupom.codigo] = aplicado

        for cupom in cupons_globais:
            nominal = self._calcular_desconto_nominal(cupom, subtotal_bruto)
            aplicado = self._distribuir_desconto_global(
                nominal, bruto_por_categoria, restante_por_categoria
            )
            valor_por_codigo[cupom.codigo] = aplicado

        descontos_aplicados = [
            DescontoAplicado(
                codigo=cupom.codigo,
                tipo=cupom.tipo,
                exclusivo=cupom.exclusivo,
                categoria_elegivel=cupom.categoria_elegivel,
                valor_desconto=valor_por_codigo[cupom.codigo],
            )
            for cupom in cupons_elegiveis
        ]
        total_descontos = round(sum(valor_por_codigo.values()), 2) + 0.0
        return descontos_aplicados, total_descontos, restante_por_categoria

    def _calcular_impostos(
        self, valores_liquidos: dict[CategoriaProduto, float]
    ) -> dict[CategoriaProduto, float]:
        """Calcula os impostos por categoria sobre os respectivos valores líquidos."""
        impostos: dict[CategoriaProduto, float] = {}
        for categoria in CategoriaProduto:
            base = max(0.0, valores_liquidos.get(categoria, 0.0))
            aliquota = self._aliquotas_imposto[categoria]
            impostos[categoria] = round(base * aliquota, 2) + 0.0
        return impostos

    def _calcular_valor_frete(
        self,
        peso_total: float,
        valor_liquido: float,
        modalidade: ModalidadeFrete,
    ) -> float:
        """Aplica frete grátis padrão e faixas de peso conforme a modalidade."""
        if not self._itens or peso_total <= 0.0:
            return 0.0

        if (
            modalidade == ModalidadeFrete.PADRAO
            and valor_liquido >= self._valor_minimo_frete_gratis
        ):
            return 0.0

        valor_base = self._obter_frete_por_peso(peso_total)
        if modalidade == ModalidadeFrete.EXPRESSA:
            valor_base *= MULTIPLICADOR_FRETE_EXPRESSO
        return round(valor_base, 2) + 0.0

    def _obter_frete_por_peso(self, peso_total: float) -> float:
        """Determina o frete padrão base de acordo com a faixa de peso."""
        for peso_maximo, tarifa in FAIXAS_PESO_FRETE:
            if peso_total <= peso_maximo:
                return tarifa
        excedente = peso_total - PESO_LIMITE_FAIXA_BASE
        return FRETE_BASE_ACIMA_LIMITE + excedente * FRETE_ADICIONAL_POR_KG
