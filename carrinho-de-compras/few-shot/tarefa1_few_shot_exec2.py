"""Sistema de controle de carrinho de compras."""

from dataclasses import dataclass
from enum import Enum
import math


class CategoriaProduto(Enum):
    """Categorias de produtos comercializados no sistema."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(Enum):
    """Modalidades de cálculo suportadas para cupons de desconto."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class ModalidadeFrete(Enum):
    """Opções de entrega disponíveis para o pedido."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"


VALOR_MINIMO_FRETE_GRATIS_PADRAO = 200.0
TARIFA_KG_EXCEDENTE = 3.5

FAIXAS_FRETE_KG: tuple[tuple[float, float], ...] = (
    (1.0, 12.0),
    (5.0, 22.0),
    (10.0, 35.0),
    (20.0, 55.0),
)

MULTIPLICADOR_FRETE: dict[ModalidadeFrete, float] = {
    ModalidadeFrete.PADRAO: 1.0,
    ModalidadeFrete.EXPRESSA: 1.8,
}

ALIQUOTAS_IMPOSTO: dict[CategoriaProduto, float] = {
    CategoriaProduto.ALIMENTOS: 0.07,
    CategoriaProduto.ELETRONICOS: 0.18,
    CategoriaProduto.VESTUARIO: 0.12,
    CategoriaProduto.LIVROS: 0.0,
}


class ErroCarrinho(Exception):
    """Exceção base para erros de regra de negócio do carrinho."""


class ItemNaoEncontradoError(ErroCarrinho):
    """Lançada quando o produto consultado não está no carrinho."""


class CupomInvalidoError(ErroCarrinho):
    """Lançada quando um cupom não atende às regras de aplicação."""


class ConflitoCupomError(ErroCarrinho):
    """Lançada ao tentar combinar cupons incompatíveis entre si."""


def _validar_texto_obrigatorio(valor: str, nome_campo: str) -> str:
    """Valida que o texto não é vazio e retorna sua versão normalizada."""
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"{nome_campo} deve ser um texto não vazio.")
    return valor.strip()


def _validar_numero_finito(
    valor: float,
    nome_campo: str,
    *,
    estritamente_positivo: bool = False,
) -> float:
    """Valida limites numéricos finitos excluindo booleanos."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ValueError(f"{nome_campo} deve ser um valor numérico.")
    numero = float(valor)
    if not math.isfinite(numero):
        raise ValueError(f"{nome_campo} deve ser um número finito.")
    if estritamente_positivo and numero <= 0.0:
        raise ValueError(f"{nome_campo} deve ser positivo.")
    if not estritamente_positivo and numero < 0.0:
        raise ValueError(f"{nome_campo} não pode ser negativo.")
    return numero


def _validar_inteiro_positivo(valor: int, nome_campo: str) -> int:
    """Garante que o valor seja um inteiro estritamente positivo."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ValueError(f"{nome_campo} deve ser um número inteiro positivo.")
    return valor


def _distribuir_proporcionalmente(
    total: int,
    pesos: dict[CategoriaProduto, int],
) -> dict[CategoriaProduto, int]:
    """Distribui um total inteiro entre categorias sem perda de centavos."""
    soma_pesos = sum(pesos.values())
    if total <= 0 or soma_pesos <= 0:
        return {categoria: 0 for categoria in pesos}

    alocacao: dict[CategoriaProduto, int] = {}
    restos: list[tuple[int, CategoriaProduto]] = []
    alocado = 0

    for categoria, peso in pesos.items():
        numerador = total * peso
        parte_inteira = numerador // soma_pesos
        resto = numerador % soma_pesos
        alocacao[categoria] = parte_inteira
        alocado += parte_inteira
        restos.append((resto, categoria))

    faltante = total - alocado
    if faltante > 0:
        restos.sort(key=lambda item: item[0], reverse=True)
        for _, categoria in restos[:faltante]:
            alocacao[categoria] += 1

    return alocacao


@dataclass(frozen=True)
class Produto:
    """Representa um produto disponível para compra."""

    identificador: str
    nome: str
    preco_unitario: float
    categoria: CategoriaProduto
    peso_kg: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "identificador",
            _validar_texto_obrigatorio(self.identificador, "Identificador do produto"),
        )
        object.__setattr__(
            self,
            "nome",
            _validar_texto_obrigatorio(self.nome, "Nome do produto"),
        )
        object.__setattr__(
            self,
            "preco_unitario",
            _validar_numero_finito(self.preco_unitario, "Preço unitário"),
        )
        if not isinstance(self.categoria, CategoriaProduto):
            raise ValueError("Categoria de produto inválida.")
        object.__setattr__(
            self,
            "peso_kg",
            _validar_numero_finito(self.peso_kg, "Peso em quilogramas"),
        )


@dataclass
class ItemCarrinho:
    """Associa um produto à sua quantidade dentro do carrinho."""

    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValueError("Produto inválido.")
        _validar_inteiro_positivo(self.quantidade, "Quantidade")

    @property
    def subtotal_bruto(self) -> float:
        """Retorna o valor bruto total deste item."""
        return round(self.produto.preco_unitario * self.quantidade, 2)

    @property
    def peso_total_kg(self) -> float:
        """Retorna o peso acumulado do item em quilogramas."""
        return round(self.produto.peso_kg * self.quantidade, 4)


@dataclass(frozen=True)
class Cupom:
    """Define um cupom de desconto percentual ou de valor fixo."""

    codigo: str
    tipo: TipoDesconto
    valor: float
    exclusivo: bool = False
    valor_minimo: float | None = None
    categoria_elegivel: CategoriaProduto | None = None

    def __post_init__(self) -> None:
        codigo_normalizado = _validar_texto_obrigatorio(
            self.codigo,
            "Código do cupom",
        ).upper()
        object.__setattr__(self, "codigo", codigo_normalizado)

        if not isinstance(self.tipo, TipoDesconto):
            raise ValueError("Tipo de desconto inválido.")

        valor_validado = _validar_numero_finito(
            self.valor,
            "Valor do cupom",
            estritamente_positivo=True,
        )
        if self.tipo == TipoDesconto.PERCENTUAL and valor_validado > 100.0:
            raise ValueError("O desconto percentual não pode exceder 100%.")
        object.__setattr__(self, "valor", valor_validado)

        if not isinstance(self.exclusivo, bool):
            raise ValueError("O atributo exclusivo deve ser booleano.")

        if self.valor_minimo is not None:
            object.__setattr__(
                self,
                "valor_minimo",
                _validar_numero_finito(self.valor_minimo, "Valor mínimo de compra"),
            )

        if (
            self.categoria_elegivel is not None
            and not isinstance(self.categoria_elegivel, CategoriaProduto)
        ):
            raise ValueError("Categoria elegível inválida.")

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
    """Registro discriminado de um cupom aplicado ao carrinho."""

    codigo: str
    tipo: TipoDesconto
    exclusivo: bool
    categoria_elegivel: CategoriaProduto | None
    valor_desconto: float


@dataclass(frozen=True)
class ImpostoCategoria:
    """Detalhamento tributário calculado para uma categoria."""

    categoria: CategoriaProduto
    subtotal_bruto: float
    desconto_aplicado: float
    base_calculo: float
    aliquota: float
    valor_imposto: float


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo estruturado completo de itens, descontos, impostos e frete."""

    itens: list[ResumoItem]
    subtotal_bruto: float
    descontos: list[DescontoAplicado]
    total_descontos: float
    subtotal_liquido: float
    impostos_por_categoria: dict[CategoriaProduto, float]
    detalhamento_impostos: list[ImpostoCategoria]
    total_impostos: float
    modalidade_frete: ModalidadeFrete
    frete: float
    total_final: float


class CarrinhoCompras:
    """Gerencia itens, cupons, cálculo de frete, impostos e resumo de compra."""

    def __init__(
        self,
        valor_minimo_frete_gratis: float = VALOR_MINIMO_FRETE_GRATIS_PADRAO,
        modalidade_frete: ModalidadeFrete = ModalidadeFrete.PADRAO,
        aliquotas_imposto: dict[CategoriaProduto, float] | None = None,
    ) -> None:
        self._valor_minimo_frete_gratis = _validar_numero_finito(
            valor_minimo_frete_gratis,
            "Valor mínimo para frete grátis",
        )
        if not isinstance(modalidade_frete, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        self._modalidade_frete = modalidade_frete
        self._aliquotas_imposto = self._validar_aliquotas(
            ALIQUOTAS_IMPOSTO if aliquotas_imposto is None else aliquotas_imposto
        )
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: dict[str, Cupom] = {}

    @property
    def itens(self) -> list[ItemCarrinho]:
        """Retorna os itens atualmente presentes no carrinho."""
        return list(self._itens.values())

    @property
    def cupons_aplicados(self) -> list[Cupom]:
        """Retorna os cupons atualmente vinculados ao carrinho."""
        return list(self._cupons.values())

    @property
    def modalidade_frete(self) -> ModalidadeFrete:
        """Retorna a modalidade de frete configurada no carrinho."""
        return self._modalidade_frete

    def definir_modalidade_frete(self, modalidade: ModalidadeFrete) -> None:
        """Define a modalidade padrão utilizada para o cálculo de frete."""
        if not isinstance(modalidade, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        self._modalidade_frete = modalidade

    def adicionar_produto(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        """Adiciona um produto ao carrinho ou incrementa sua quantidade."""
        if not isinstance(produto, Produto):
            raise ValueError("Produto inválido.")
        _validar_inteiro_positivo(quantidade, "Quantidade")

        item_existente = self._itens.get(produto.identificador)
        if item_existente is not None:
            if item_existente.produto != produto:
                raise ValueError(
                    f"Produto {produto.identificador} já existe no carrinho com atributos distintos."
                )
            item_existente.quantidade += quantidade
            return item_existente

        novo_item = ItemCarrinho(produto=produto, quantidade=quantidade)
        self._itens[produto.identificador] = novo_item
        return novo_item

    def atualizar_quantidade(self, produto_id: str, nova_quantidade: int) -> ItemCarrinho:
        """Atualiza a quantidade de um produto já presente no carrinho."""
        id_limpo = _validar_texto_obrigatorio(produto_id, "Identificador do produto")
        _validar_inteiro_positivo(nova_quantidade, "Nova quantidade")
        item = self._obter_item(id_limpo)
        item.quantidade = nova_quantidade
        return item

    def remover_item(self, produto_id: str) -> ItemCarrinho:
        """Remove e retorna o item correspondente ao identificador informado."""
        id_limpo = _validar_texto_obrigatorio(produto_id, "Identificador do produto")
        item = self._obter_item(id_limpo)
        del self._itens[id_limpo]
        return item

    def aplicar_cupom(self, cupom: Cupom) -> None:
        """Valida e aplica um cupom de desconto ao carrinho."""
        if not isinstance(cupom, Cupom):
            raise ValueError("Cupom inválido.")
        if cupom.codigo in self._cupons:
            raise CupomInvalidoError(f"O cupom {cupom.codigo} já foi aplicado.")

        if self._cupons:
            if cupom.exclusivo:
                raise ConflitoCupomError(
                    f"O cupom exclusivo {cupom.codigo} não pode ser combinado com outros cupons."
                )
            if any(aplicado.exclusivo for aplicado in self._cupons.values()):
                raise ConflitoCupomError(
                    "Não é possível adicionar cupons enquanto houver um cupom exclusivo aplicado."
                )

        subtotal_bruto = self.calcular_subtotal_bruto()
        if cupom.valor_minimo is not None and subtotal_bruto < cupom.valor_minimo:
            raise CupomInvalidoError(
                f"O cupom {cupom.codigo} exige compra mínima de R$ {cupom.valor_minimo:.2f}."
            )

        if cupom.categoria_elegivel is not None and not any(
            item.produto.categoria == cupom.categoria_elegivel
            for item in self._itens.values()
        ):
            raise CupomInvalidoError(
                f"O cupom {cupom.codigo} é restrito à categoria {cupom.categoria_elegivel.value}."
            )

        self._cupons[cupom.codigo] = cupom

    def remover_cupom(self, codigo: str) -> Cupom:
        """Remove e retorna um cupom previamente aplicado pelo código."""
        codigo_limpo = _validar_texto_obrigatorio(codigo, "Código do cupom").upper()
        cupom = self._cupons.get(codigo_limpo)
        if cupom is None:
            raise CupomInvalidoError(f"Cupom {codigo_limpo} não está aplicado no carrinho.")
        del self._cupons[codigo_limpo]
        return cupom

    def calcular_subtotal_bruto(self) -> float:
        """Calcula o subtotal bruto de todos os itens no carrinho."""
        total_centavos = sum(self._bruto_por_categoria_centavos().values())
        return round(total_centavos / 100.0, 2)

    def calcular_peso_total(self) -> float:
        """Calcula o peso total em quilogramas dos itens no carrinho."""
        return round(
            sum(item.produto.peso_kg * item.quantidade for item in self._itens.values()),
            4,
        )

    def calcular_descontos(self) -> list[DescontoAplicado]:
        """Calcula os descontos discriminados de todos os cupons aplicados."""
        descontos, _, _ = self._calcular_distribuicao_descontos()
        return descontos

    def calcular_frete(self, modalidade: ModalidadeFrete | None = None) -> float:
        """Calcula o valor do frete considerando peso, modalidade e valor líquido."""
        modalidade_efetiva = self._resolver_modalidade_frete(modalidade)
        _, _, restante_por_cat = self._calcular_distribuicao_descontos()
        subtotal_liquido = round(sum(restante_por_cat.values()) / 100.0, 2)
        return self._calcular_valor_frete(modalidade_efetiva, subtotal_liquido)

    def calcular_impostos(self) -> dict[CategoriaProduto, float]:
        """Calcula o imposto devido por categoria após aplicação proporcional dos descontos."""
        _, desconto_por_cat, restante_por_cat = self._calcular_distribuicao_descontos()
        bruto_por_cat = self._bruto_por_categoria_centavos()
        detalhamento = self._montar_detalhamento_impostos(
            bruto_por_cat,
            desconto_por_cat,
            restante_por_cat,
        )
        return {registro.categoria: registro.valor_imposto for registro in detalhamento}

    def gerar_resumo(
        self,
        modalidade_frete: ModalidadeFrete | None = None,
    ) -> ResumoCompra:
        """Gera o resumo completo e estruturado da compra."""
        modalidade_efetiva = self._resolver_modalidade_frete(modalidade_frete)
        bruto_por_cat = self._bruto_por_categoria_centavos()
        descontos, desconto_por_cat, restante_por_cat = self._calcular_distribuicao_descontos()

        subtotal_bruto = round(sum(bruto_por_cat.values()) / 100.0, 2)
        total_descontos = round(sum(desconto_por_cat.values()) / 100.0, 2)
        subtotal_liquido = round(sum(restante_por_cat.values()) / 100.0, 2)

        detalhamento_impostos = self._montar_detalhamento_impostos(
            bruto_por_cat,
            desconto_por_cat,
            restante_por_cat,
        )
        impostos_por_categoria = {
            registro.categoria: registro.valor_imposto
            for registro in detalhamento_impostos
        }
        total_impostos = round(
            sum(registro.valor_imposto for registro in detalhamento_impostos),
            2,
        )

        frete = self._calcular_valor_frete(modalidade_efetiva, subtotal_liquido)
        total_final = round(subtotal_liquido + total_impostos + frete, 2)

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

        return ResumoCompra(
            itens=itens_resumo,
            subtotal_bruto=subtotal_bruto,
            descontos=descontos,
            total_descontos=total_descontos,
            subtotal_liquido=subtotal_liquido,
            impostos_por_categoria=impostos_por_categoria,
            detalhamento_impostos=detalhamento_impostos,
            total_impostos=total_impostos,
            modalidade_frete=modalidade_efetiva,
            frete=frete,
            total_final=total_final,
        )

    def _validar_aliquotas(
        self,
        aliquotas: dict[CategoriaProduto, float],
    ) -> dict[CategoriaProduto, float]:
        """Valida que todas as categorias possuem alíquotas entre 0 e 1."""
        if not isinstance(aliquotas, dict):
            raise ValueError("As alíquotas de imposto devem ser fornecidas em um dicionário.")
        validadas: dict[CategoriaProduto, float] = {}
        for categoria in CategoriaProduto:
            if categoria not in aliquotas:
                raise ValueError(f"Alíquota ausente para a categoria {categoria.value}.")
            aliquota = _validar_numero_finito(
                aliquotas[categoria],
                f"Alíquota de {categoria.value}",
            )
            if aliquota > 1.0:
                raise ValueError(
                    f"A alíquota de {categoria.value} deve estar entre 0.0 e 1.0."
                )
            validadas[categoria] = aliquota
        return validadas

    def _obter_item(self, produto_id: str) -> ItemCarrinho:
        """Retorna um item do carrinho ou lança ItemNaoEncontradoError."""
        item = self._itens.get(produto_id)
        if item is None:
            raise ItemNaoEncontradoError(f"Produto {produto_id} não encontrado no carrinho.")
        return item

    def _resolver_modalidade_frete(
        self,
        modalidade: ModalidadeFrete | None,
    ) -> ModalidadeFrete:
        """Valida e resolve a modalidade de frete efetiva."""
        if modalidade is None:
            return self._modalidade_frete
        if not isinstance(modalidade, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        return modalidade

    def _bruto_por_categoria_centavos(self) -> dict[CategoriaProduto, int]:
        """Agrega os subtotais brutos em centavos por categoria de produto."""
        bruto: dict[CategoriaProduto, int] = {}
        for item in self._itens.values():
            categoria = item.produto.categoria
            item_centavos = round(item.produto.preco_unitario * item.quantidade * 100)
            bruto[categoria] = bruto.get(categoria, 0) + item_centavos
        return bruto

    def _calcular_distribuicao_descontos(
        self,
    ) -> tuple[
        list[DescontoAplicado],
        dict[CategoriaProduto, int],
        dict[CategoriaProduto, int],
    ]:
        """Calcula e distribui descontos por cupom e por categoria respeitando os tetos."""
        bruto_por_cat = self._bruto_por_categoria_centavos()
        subtotal_bruto_centavos = sum(bruto_por_cat.values())
        restante_por_cat = dict(bruto_por_cat)
        desconto_por_cat = {categoria: 0 for categoria in bruto_por_cat}
        descontos_aplicados: list[DescontoAplicado] = []

        for cupom in self._cupons.values():
            categorias_elegiveis = self._categorias_elegiveis_cupom(cupom, bruto_por_cat)
            base_restante = sum(restante_por_cat[cat] for cat in categorias_elegiveis)
            valor_minimo_centavos = (
                round(cupom.valor_minimo * 100) if cupom.valor_minimo is not None else 0
            )

            if (
                not categorias_elegiveis
                or subtotal_bruto_centavos < valor_minimo_centavos
                or base_restante <= 0
            ):
                descontos_aplicados.append(
                    DescontoAplicado(
                        codigo=cupom.codigo,
                        tipo=cupom.tipo,
                        exclusivo=cupom.exclusivo,
                        categoria_elegivel=cupom.categoria_elegivel,
                        valor_desconto=0.0,
                    )
                )
                continue

            alocacao_cat = self._alocar_desconto_cupom(
                cupom,
                categorias_elegiveis,
                bruto_por_cat,
                restante_por_cat,
            )

            total_cupom_centavos = 0
            for categoria, desejado in alocacao_cat.items():
                aplicado = min(desejado, restante_por_cat[categoria])
                restante_por_cat[categoria] -= aplicado
                desconto_por_cat[categoria] += aplicado
                total_cupom_centavos += aplicado

            descontos_aplicados.append(
                DescontoAplicado(
                    codigo=cupom.codigo,
                    tipo=cupom.tipo,
                    exclusivo=cupom.exclusivo,
                    categoria_elegivel=cupom.categoria_elegivel,
                    valor_desconto=round(total_cupom_centavos / 100.0, 2),
                )
            )

        return descontos_aplicados, desconto_por_cat, restante_por_cat

    def _categorias_elegiveis_cupom(
        self,
        cupom: Cupom,
        bruto_por_cat: dict[CategoriaProduto, int],
    ) -> list[CategoriaProduto]:
        """Retorna as categorias presentes no carrinho elegíveis ao cupom."""
        if cupom.categoria_elegivel is None:
            return list(bruto_por_cat.keys())
        if cupom.categoria_elegivel in bruto_por_cat:
            return [cupom.categoria_elegivel]
        return []

    def _alocar_desconto_cupom(
        self,
        cupom: Cupom,
        categorias_elegiveis: list[CategoriaProduto],
        bruto_por_cat: dict[CategoriaProduto, int],
        restante_por_cat: dict[CategoriaProduto, int],
    ) -> dict[CategoriaProduto, int]:
        """Calcula a parcela bruta pretendida do cupom em cada categoria elegível."""
        if cupom.tipo == TipoDesconto.PERCENTUAL:
            pesos_brutos = {cat: bruto_por_cat[cat] for cat in categorias_elegiveis}
            base_bruta = sum(pesos_brutos.values())
            desconto_total = round(base_bruta * (cupom.valor / 100.0))
            return _distribuir_proporcionalmente(desconto_total, pesos_brutos)

        pesos_restantes = {cat: restante_por_cat[cat] for cat in categorias_elegiveis}
        base_restante = sum(pesos_restantes.values())
        desconto_fixo = min(round(cupom.valor * 100), base_restante)
        return _distribuir_proporcionalmente(desconto_fixo, pesos_restantes)

    def _montar_detalhamento_impostos(
        self,
        bruto_por_cat: dict[CategoriaProduto, int],
        desconto_por_cat: dict[CategoriaProduto, int],
        restante_por_cat: dict[CategoriaProduto, int],
    ) -> list[ImpostoCategoria]:
        """Monta o detalhamento de impostos por categoria após os descontos."""
        detalhamento: list[ImpostoCategoria] = []
        for categoria, bruto_centavos in bruto_por_cat.items():
            base_calculo = round(restante_por_cat[categoria] / 100.0, 2)
            aliquota = self._aliquotas_imposto[categoria]
            valor_imposto = round(base_calculo * aliquota, 2)
            detalhamento.append(
                ImpostoCategoria(
                    categoria=categoria,
                    subtotal_bruto=round(bruto_centavos / 100.0, 2),
                    desconto_aplicado=round(desconto_por_cat[categoria] / 100.0, 2),
                    base_calculo=base_calculo,
                    aliquota=aliquota,
                    valor_imposto=valor_imposto,
                )
            )
        return detalhamento

    def _calcular_valor_frete(
        self,
        modalidade: ModalidadeFrete,
        subtotal_liquido: float,
    ) -> float:
        """Calcula o frete com isenção para modalidade padrão acima ou igual ao mínimo."""
        if not self._itens:
            return 0.0
        peso_total = self.calcular_peso_total()
        if peso_total <= 0.0:
            return 0.0
        if (
            modalidade == ModalidadeFrete.PADRAO
            and subtotal_liquido >= self._valor_minimo_frete_gratis
        ):
            return 0.0

        valor_base = self._calcular_frete_por_peso(peso_total)
        return round(valor_base * MULTIPLICADOR_FRETE[modalidade], 2)

    def _calcular_frete_por_peso(self, peso_kg: float) -> float:
        """Determina o frete base segundo as faixas de peso configuradas."""
        for limite_kg, valor_faixa in FAIXAS_FRETE_KG:
            if peso_kg <= limite_kg:
                return valor_faixa
        maior_limite_kg, maior_valor = FAIXAS_FRETE_KG[-1]
        return maior_valor + (peso_kg - maior_limite_kg) * TARIFA_KG_EXCEDENTE
