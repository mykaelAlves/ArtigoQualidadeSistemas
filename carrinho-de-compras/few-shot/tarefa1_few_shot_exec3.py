"""Sistema de controle de carrinho de compras."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR, ROUND_HALF_UP
from enum import Enum
import math


CENTAVO = Decimal("0.01")
VALOR_MINIMO_FRETE_GRATIS_PADRAO = 200.0


def _validar_texto(valor: str, nome_campo: str) -> str:
    """Valida e normaliza uma string obrigatória não vazia."""
    if not isinstance(valor, str) or not valor.strip():
        raise ValueError(f"{nome_campo} não pode ser vazio.")
    return valor.strip()


def _validar_numero(
    valor: float,
    nome_campo: str,
    *,
    permitir_zero: bool = True,
) -> float:
    """Valida que um valor numérico é finito e respeita o limite inferior."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise ValueError(f"{nome_campo} deve ser numérico.")
    valor_float = float(valor)
    if not math.isfinite(valor_float):
        raise ValueError(f"{nome_campo} deve ser um número finito.")
    if permitir_zero and valor_float < 0.0:
        raise ValueError(f"{nome_campo} não pode ser negativo.")
    if not permitir_zero and valor_float <= 0.0:
        raise ValueError(f"{nome_campo} deve ser positivo.")
    return valor_float


def _validar_inteiro_positivo(valor: int, nome_campo: str) -> int:
    """Valida que o valor informado é um inteiro estritamente positivo."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ValueError(f"{nome_campo} deve ser um inteiro positivo.")
    return valor


def _para_decimal(valor: float) -> Decimal:
    """Converte um valor float para Decimal preservando a representação decimal."""
    return Decimal(str(valor))


def _arredondar(valor: Decimal) -> Decimal:
    """Arredonda um valor monetário para duas casas decimais."""
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _para_float(valor: Decimal) -> float:
    """Converte um valor Decimal arredondado para float."""
    arredondado = _arredondar(valor)
    if arredondado == Decimal("0.00"):
        return 0.0
    return float(arredondado)


class CategoriaProduto(Enum):
    """Categorias de produtos disponíveis no carrinho."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(Enum):
    """Tipos de cálculo aceitos para cupons de desconto."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class ModalidadeFrete(Enum):
    """Modalidades disponíveis para entrega dos itens."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"


ALIQUOTAS_IMPOSTO_PADRAO: dict[CategoriaProduto, float] = {
    CategoriaProduto.ALIMENTOS: 0.07,
    CategoriaProduto.ELETRONICOS: 0.18,
    CategoriaProduto.VESTUARIO: 0.12,
    CategoriaProduto.LIVROS: 0.0,
}


class ErroCarrinho(Exception):
    """Exceção base para erros de regra de negócio do carrinho."""


class ItemNaoEncontradoError(ErroCarrinho):
    """Lançada quando o produto informado não está presente no carrinho."""


class CupomError(ErroCarrinho):
    """Exceção base para erros relacionados à aplicação de cupons."""


class CupomDuplicadoError(CupomError):
    """Lançada quando um cupom com o mesmo código já foi aplicado."""


class ConflitoCupomError(CupomError):
    """Lançada quando há conflito entre cupons exclusivos e cumulativos."""


class CupomInelegivelError(CupomError):
    """Lançada quando o carrinho não atende aos critérios do cupom."""


class CupomNaoEncontradoError(CupomError):
    """Lançada quando o código de cupom informado não está aplicado ao carrinho."""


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
            _validar_texto(self.identificador, "Identificador do produto"),
        )
        object.__setattr__(self, "nome", _validar_texto(self.nome, "Nome do produto"))
        if not isinstance(self.categoria, CategoriaProduto):
            raise ValueError("Categoria do produto inválida.")
        object.__setattr__(
            self,
            "preco_unitario",
            _validar_numero(self.preco_unitario, "Preço unitário", permitir_zero=True),
        )
        object.__setattr__(
            self,
            "peso_kg",
            _validar_numero(self.peso_kg, "Peso do produto", permitir_zero=True),
        )


@dataclass
class ItemCarrinho:
    """Representa um produto e sua respectiva quantidade no carrinho."""

    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValueError("Produto inválido.")
        _validar_inteiro_positivo(self.quantidade, "Quantidade")

    @property
    def subtotal(self) -> float:
        """Calcula o subtotal bruto do item."""
        return _para_float(_para_decimal(self.produto.preco_unitario) * self.quantidade)

    @property
    def peso_total_kg(self) -> float:
        """Calcula o peso total do item em quilogramas."""
        return float(_para_decimal(self.produto.peso_kg) * self.quantidade)


@dataclass(frozen=True)
class Cupom:
    """Representa um cupom de desconto percentual ou de valor fixo.

    Para ``TipoDesconto.PERCENTUAL``, ``valor`` indica o percentual entre 0 e 100
    (por exemplo, ``15.0`` representa 15%).
    """

    codigo: str
    tipo: TipoDesconto
    valor: float
    exclusivo: bool = False
    valor_minimo: float | None = None
    categoria_elegivel: CategoriaProduto | None = None

    def __post_init__(self) -> None:
        codigo_normalizado = _validar_texto(self.codigo, "Código do cupom").upper()
        object.__setattr__(self, "codigo", codigo_normalizado)
        if not isinstance(self.tipo, TipoDesconto):
            raise ValueError("Tipo de desconto inválido.")

        valor_validado = _validar_numero(
            self.valor,
            "Valor do desconto",
            permitir_zero=False,
        )
        if self.tipo == TipoDesconto.PERCENTUAL and valor_validado > 100.0:
            raise ValueError("Desconto percentual não pode ultrapassar 100%.")
        object.__setattr__(self, "valor", valor_validado)

        if not isinstance(self.exclusivo, bool):
            raise ValueError("Indicador de exclusividade deve ser booleano.")
        if self.valor_minimo is not None:
            object.__setattr__(
                self,
                "valor_minimo",
                _validar_numero(
                    self.valor_minimo,
                    "Valor mínimo de compra",
                    permitir_zero=True,
                ),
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
class FaixaPesoFrete:
    """Define uma faixa de peso e seus respectivos valores de frete."""

    peso_maximo_kg: float | None
    valor_padrao: float
    valor_expresso: float
    adicional_kg_padrao: float = 0.0
    adicional_kg_expresso: float = 0.0

    def __post_init__(self) -> None:
        if self.peso_maximo_kg is not None:
            object.__setattr__(
                self,
                "peso_maximo_kg",
                _validar_numero(
                    self.peso_maximo_kg,
                    "Peso máximo da faixa",
                    permitir_zero=False,
                ),
            )
        object.__setattr__(
            self,
            "valor_padrao",
            _validar_numero(self.valor_padrao, "Valor padrão do frete"),
        )
        object.__setattr__(
            self,
            "valor_expresso",
            _validar_numero(self.valor_expresso, "Valor expresso do frete"),
        )
        object.__setattr__(
            self,
            "adicional_kg_padrao",
            _validar_numero(self.adicional_kg_padrao, "Adicional por kg padrão"),
        )
        object.__setattr__(
            self,
            "adicional_kg_expresso",
            _validar_numero(self.adicional_kg_expresso, "Adicional por kg expresso"),
        )


FAIXAS_FRETE_PADRAO: tuple[FaixaPesoFrete, ...] = (
    FaixaPesoFrete(peso_maximo_kg=1.0, valor_padrao=12.0, valor_expresso=24.0),
    FaixaPesoFrete(peso_maximo_kg=5.0, valor_padrao=22.0, valor_expresso=40.0),
    FaixaPesoFrete(peso_maximo_kg=10.0, valor_padrao=35.0, valor_expresso=65.0),
    FaixaPesoFrete(
        peso_maximo_kg=None,
        valor_padrao=35.0,
        valor_expresso=65.0,
        adicional_kg_padrao=3.5,
        adicional_kg_expresso=6.5,
    ),
)


@dataclass(frozen=True)
class ItemResumo:
    """Instantâneo imutável de um item no resumo da compra."""

    identificador: str
    nome: str
    categoria: CategoriaProduto
    quantidade: int
    preco_unitario: float
    peso_total_kg: float
    subtotal: float


@dataclass(frozen=True)
class DescontoAplicado:
    """Representa o desconto efetivamente concedido por um cupom."""

    codigo: str
    tipo: TipoDesconto
    exclusivo: bool
    categoria_elegivel: CategoriaProduto | None
    valor_desconto: float


@dataclass(frozen=True)
class ImpostoCategoria:
    """Detalhamento tributário calculado para uma categoria de produto."""

    categoria: CategoriaProduto
    subtotal_bruto: float
    desconto_proporcional: float
    base_calculo: float
    aliquota: float
    valor_imposto: float


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo estruturado da compra com totais, descontos, impostos e frete.

    O ``total_final`` corresponde a ``subtotal_liquido + imposto_total + valor_frete``.
    """

    itens: tuple[ItemResumo, ...]
    subtotal_bruto: float
    descontos_discriminados: tuple[DescontoAplicado, ...]
    desconto_total: float
    subtotal_liquido: float
    impostos_por_categoria: dict[CategoriaProduto, ImpostoCategoria]
    imposto_total: float
    modalidade_frete: ModalidadeFrete
    valor_frete: float
    total_final: float


def _distribuir_centavos(
    total: Decimal,
    pesos: dict[CategoriaProduto, Decimal],
) -> dict[CategoriaProduto, Decimal]:
    """Distribui um valor proporcionalmente garantindo exatidão até o centavo."""
    total_arredondado = _arredondar(total)
    if total_arredondado <= Decimal("0.00") or not pesos:
        return {categoria: Decimal("0.00") for categoria in pesos}

    soma_pesos = sum(pesos.values(), Decimal("0"))
    if soma_pesos <= Decimal("0"):
        return {categoria: Decimal("0.00") for categoria in pesos}

    cotas: dict[CategoriaProduto, Decimal] = {}
    restos: list[tuple[Decimal, str, CategoriaProduto]] = []
    for categoria, peso in pesos.items():
        exato = (total_arredondado * peso) / soma_pesos
        piso = exato.quantize(CENTAVO, rounding=ROUND_FLOOR)
        cotas[categoria] = piso
        restos.append((exato - piso, categoria.value, categoria))

    faltantes = int((total_arredondado - sum(cotas.values(), Decimal("0.00"))) / CENTAVO)
    restos.sort(key=lambda item: (-item[0], item[1]))
    for _, _, categoria in restos[:faltantes]:
        cotas[categoria] += CENTAVO

    return cotas


class CarrinhoCompras:
    """Gerencia itens, cupons de desconto, frete, impostos e resumo da compra."""

    def __init__(
        self,
        valor_minimo_frete_gratis: float = VALOR_MINIMO_FRETE_GRATIS_PADRAO,
        aliquotas_imposto: dict[CategoriaProduto, float] | None = None,
        faixas_frete: tuple[FaixaPesoFrete, ...] | list[FaixaPesoFrete] = FAIXAS_FRETE_PADRAO,
        modalidade_frete: ModalidadeFrete = ModalidadeFrete.PADRAO,
    ) -> None:
        self._valor_minimo_frete_gratis = _para_decimal(
            _validar_numero(
                valor_minimo_frete_gratis,
                "Valor mínimo para frete grátis",
                permitir_zero=True,
            )
        )
        self._aliquotas_imposto = self._validar_aliquotas(aliquotas_imposto)
        self._faixas_frete = self._validar_faixas_frete(faixas_frete)
        if not isinstance(modalidade_frete, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        self._modalidade_frete = modalidade_frete
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: dict[str, Cupom] = {}

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        """Adiciona um produto ao carrinho ou soma a quantidade se já existir."""
        if not isinstance(produto, Produto):
            raise ValueError("Produto inválido.")
        _validar_inteiro_positivo(quantidade, "Quantidade")

        item_existente = self._itens.get(produto.identificador)
        if item_existente is not None:
            if item_existente.produto != produto:
                raise ValueError(
                    f"Já existe produto cadastrado com identificador {produto.identificador} "
                    "e atributos distintos."
                )
            item_existente.quantidade += quantidade
            return item_existente

        item = ItemCarrinho(produto=produto, quantidade=quantidade)
        self._itens[produto.identificador] = item
        return item

    def atualizar_quantidade(
        self,
        identificador_produto: str,
        nova_quantidade: int,
    ) -> ItemCarrinho:
        """Atualiza a quantidade de um produto já presente no carrinho."""
        identificador = _validar_texto(identificador_produto, "Identificador do produto")
        _validar_inteiro_positivo(nova_quantidade, "Nova quantidade")
        item = self._obter_item(identificador)
        item.quantidade = nova_quantidade
        return item

    def remover_item(self, identificador_produto: str) -> ItemCarrinho:
        """Remove e retorna o item correspondente ao identificador informado."""
        identificador = _validar_texto(identificador_produto, "Identificador do produto")
        self._obter_item(identificador)
        return self._itens.pop(identificador)

    def listar_itens(self) -> list[ItemCarrinho]:
        """Retorna a lista atual de itens do carrinho."""
        return list(self._itens.values())

    def aplicar_cupom(self, cupom: Cupom) -> Cupom:
        """Valida e aplica um cupom de desconto ao carrinho."""
        if not isinstance(cupom, Cupom):
            raise ValueError("Cupom inválido.")
        if cupom.codigo in self._cupons:
            raise CupomDuplicadoError(f"Cupom {cupom.codigo} já foi aplicado ao carrinho.")

        self._validar_conflito_cupom(cupom)
        self._validar_elegibilidade_cupom(cupom)

        self._cupons[cupom.codigo] = cupom
        return cupom

    def remover_cupom(self, codigo: str) -> Cupom:
        """Remove e retorna um cupom aplicado pelo código informado."""
        codigo_normalizado = _validar_texto(codigo, "Código do cupom").upper()
        if codigo_normalizado not in self._cupons:
            raise CupomNaoEncontradoError(
                f"Cupom {codigo_normalizado} não está aplicado ao carrinho."
            )
        return self._cupons.pop(codigo_normalizado)

    def listar_cupons(self) -> list[Cupom]:
        """Retorna os cupons atualmente aplicados ao carrinho."""
        return list(self._cupons.values())

    def definir_modalidade_frete(self, modalidade: ModalidadeFrete) -> None:
        """Define a modalidade padrão de frete utilizada no carrinho."""
        if not isinstance(modalidade, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        self._modalidade_frete = modalidade

    def calcular_subtotal_bruto(self) -> float:
        """Calcula a soma bruta de todos os itens presentes no carrinho."""
        return _para_float(self._calcular_subtotal_bruto_decimal())

    def calcular_peso_total(self) -> float:
        """Calcula o peso total dos itens do carrinho em quilogramas."""
        return float(self._calcular_peso_total_decimal())

    def calcular_frete(self, modalidade: ModalidadeFrete | None = None) -> float:
        """Calcula o valor do frete para a modalidade informada ou configurada."""
        modalidade_efetiva = self._resolver_modalidade_frete(modalidade)
        bruto_por_categoria = self._calcular_totais_por_categoria_decimal()
        subtotal_bruto = sum(bruto_por_categoria.values(), Decimal("0.00"))
        _, desconto_por_categoria = self._calcular_descontos_detalhados(
            bruto_por_categoria,
            subtotal_bruto,
        )
        desconto_total = sum(desconto_por_categoria.values(), Decimal("0.00"))
        subtotal_liquido = max(Decimal("0.00"), subtotal_bruto - desconto_total)
        peso_total = self._calcular_peso_total_decimal()
        return _para_float(
            self._calcular_frete_decimal(peso_total, subtotal_liquido, modalidade_efetiva)
        )

    def calcular_impostos(self) -> dict[CategoriaProduto, ImpostoCategoria]:
        """Calcula os impostos discriminados por categoria presente no carrinho."""
        bruto_por_categoria = self._calcular_totais_por_categoria_decimal()
        subtotal_bruto = sum(bruto_por_categoria.values(), Decimal("0.00"))
        _, desconto_por_categoria = self._calcular_descontos_detalhados(
            bruto_por_categoria,
            subtotal_bruto,
        )
        impostos, _ = self._calcular_impostos_detalhados(
            bruto_por_categoria,
            desconto_por_categoria,
        )
        return impostos

    def gerar_resumo(
        self,
        modalidade_frete: ModalidadeFrete | None = None,
    ) -> ResumoCompra:
        """Gera um resumo estruturado completo com itens, descontos, impostos, frete e total."""
        modalidade_efetiva = self._resolver_modalidade_frete(modalidade_frete)
        bruto_por_categoria = self._calcular_totais_por_categoria_decimal()
        subtotal_bruto = sum(bruto_por_categoria.values(), Decimal("0.00"))

        descontos_discriminados, desconto_por_categoria = self._calcular_descontos_detalhados(
            bruto_por_categoria,
            subtotal_bruto,
        )
        desconto_total = sum(desconto_por_categoria.values(), Decimal("0.00"))
        subtotal_liquido = max(Decimal("0.00"), subtotal_bruto - desconto_total)

        impostos_por_categoria, imposto_total = self._calcular_impostos_detalhados(
            bruto_por_categoria,
            desconto_por_categoria,
        )
        peso_total = self._calcular_peso_total_decimal()
        valor_frete = self._calcular_frete_decimal(
            peso_total,
            subtotal_liquido,
            modalidade_efetiva,
        )
        total_final = subtotal_liquido + imposto_total + valor_frete

        itens_resumo = tuple(
            ItemResumo(
                identificador=item.produto.identificador,
                nome=item.produto.nome,
                categoria=item.produto.categoria,
                quantidade=item.quantidade,
                preco_unitario=item.produto.preco_unitario,
                peso_total_kg=item.peso_total_kg,
                subtotal=item.subtotal,
            )
            for item in self._itens.values()
        )

        return ResumoCompra(
            itens=itens_resumo,
            subtotal_bruto=_para_float(subtotal_bruto),
            descontos_discriminados=tuple(descontos_discriminados),
            desconto_total=_para_float(desconto_total),
            subtotal_liquido=_para_float(subtotal_liquido),
            impostos_por_categoria=impostos_por_categoria,
            imposto_total=_para_float(imposto_total),
            modalidade_frete=modalidade_efetiva,
            valor_frete=_para_float(valor_frete),
            total_final=_para_float(total_final),
        )

    def _obter_item(self, identificador: str) -> ItemCarrinho:
        """Retorna um item do carrinho ou lança ItemNaoEncontradoError."""
        item = self._itens.get(identificador)
        if item is None:
            raise ItemNaoEncontradoError(f"Produto {identificador} não encontrado no carrinho.")
        return item

    def _resolver_modalidade_frete(
        self,
        modalidade: ModalidadeFrete | None,
    ) -> ModalidadeFrete:
        """Valida e retorna a modalidade de frete efetiva."""
        if modalidade is None:
            return self._modalidade_frete
        if not isinstance(modalidade, ModalidadeFrete):
            raise ValueError("Modalidade de frete inválida.")
        return modalidade

    def _validar_aliquotas(
        self,
        aliquotas_imposto: dict[CategoriaProduto, float] | None,
    ) -> dict[CategoriaProduto, float]:
        """Valida e compõe o mapa de alíquotas tributárias por categoria."""
        aliquotas = dict(ALIQUOTAS_IMPOSTO_PADRAO)
        if aliquotas_imposto is None:
            return aliquotas
        for categoria, taxa in aliquotas_imposto.items():
            if not isinstance(categoria, CategoriaProduto):
                raise ValueError("Categoria inválida na configuração de impostos.")
            taxa_validada = _validar_numero(
                taxa,
                f"Alíquota de imposto para {categoria.value}",
                permitir_zero=True,
            )
            if taxa_validada > 1.0:
                raise ValueError("Alíquota de imposto deve estar entre 0.0 e 1.0.")
            aliquotas[categoria] = taxa_validada
        return aliquotas

    def _validar_faixas_frete(
        self,
        faixas_frete: tuple[FaixaPesoFrete, ...] | list[FaixaPesoFrete],
    ) -> tuple[FaixaPesoFrete, ...]:
        """Valida ordenação e integridade das faixas de peso para cálculo de frete."""
        faixas = tuple(faixas_frete)
        if not faixas:
            raise ValueError("Deve haver ao menos uma faixa de frete configurada.")

        limite_anterior = 0.0
        for indice, faixa in enumerate(faixas):
            if not isinstance(faixa, FaixaPesoFrete):
                raise ValueError("Faixa de frete inválida.")
            if faixa.peso_maximo_kg is None:
                if indice != len(faixas) - 1:
                    raise ValueError(
                        "Faixa sem limite superior deve ser a última da configuração."
                    )
            else:
                if faixa.peso_maximo_kg <= limite_anterior:
                    raise ValueError(
                        "Os pesos máximos das faixas de frete devem ser estritamente crescentes."
                    )
                limite_anterior = faixa.peso_maximo_kg
        return faixas

    def _validar_conflito_cupom(self, novo_cupom: Cupom) -> None:
        """Impede combinações inválidas envolvendo cupons exclusivos."""
        if not self._cupons:
            return
        if novo_cupom.exclusivo:
            raise ConflitoCupomError(
                f"Cupom exclusivo {novo_cupom.codigo} não pode ser combinado com outros cupons."
            )
        for cupom_existente in self._cupons.values():
            if cupom_existente.exclusivo:
                raise ConflitoCupomError(
                    f"Cupom exclusivo {cupom_existente.codigo} já aplicado impede "
                    "a adição de novos cupons."
                )

    def _validar_elegibilidade_cupom(self, cupom: Cupom) -> None:
        """Garante que o estado atual do carrinho satisfaz os critérios do cupom."""
        if not self._itens:
            raise CupomInelegivelError(
                "Não é possível aplicar cupom em um carrinho vazio."
            )

        bruto_por_categoria = self._calcular_totais_por_categoria_decimal()
        subtotal_bruto = sum(bruto_por_categoria.values(), Decimal("0.00"))
        if cupom.valor_minimo is not None and subtotal_bruto < _para_decimal(cupom.valor_minimo):
            raise CupomInelegivelError(
                f"Cupom {cupom.codigo} exige compra mínima de R$ {cupom.valor_minimo:.2f}."
            )
        if (
            cupom.categoria_elegivel is not None
            and bruto_por_categoria.get(cupom.categoria_elegivel, Decimal("0.00")) <= Decimal("0.00")
        ):
            raise CupomInelegivelError(
                f"Cupom {cupom.codigo} é restrito à categoria "
                f"{cupom.categoria_elegivel.value}."
            )

    def _cupom_elegivel(
        self,
        cupom: Cupom,
        bruto_por_categoria: dict[CategoriaProduto, Decimal],
        subtotal_bruto: Decimal,
    ) -> list[CategoriaProduto]:
        """Retorna as categorias elegíveis ao cupom no estado atual do carrinho."""
        if subtotal_bruto <= Decimal("0.00"):
            return []
        if cupom.valor_minimo is not None and subtotal_bruto < _para_decimal(cupom.valor_minimo):
            return []
        if cupom.categoria_elegivel is None:
            return list(bruto_por_categoria.keys())
        if bruto_por_categoria.get(cupom.categoria_elegivel, Decimal("0.00")) > Decimal("0.00"):
            return [cupom.categoria_elegivel]
        return []

    def _calcular_totais_por_categoria_decimal(self) -> dict[CategoriaProduto, Decimal]:
        """Agrupa o subtotal bruto dos itens por categoria."""
        totais: dict[CategoriaProduto, Decimal] = {}
        for item in self._itens.values():
            subtotal_item = _arredondar(
                _para_decimal(item.produto.preco_unitario) * item.quantidade
            )
            categoria = item.produto.categoria
            totais[categoria] = totais.get(categoria, Decimal("0.00")) + subtotal_item
        return totais

    def _calcular_subtotal_bruto_decimal(self) -> Decimal:
        """Retorna o subtotal bruto total em Decimal."""
        return sum(self._calcular_totais_por_categoria_decimal().values(), Decimal("0.00"))

    def _calcular_peso_total_decimal(self) -> Decimal:
        """Retorna o peso total do carrinho em Decimal."""
        return sum(
            (_para_decimal(item.produto.peso_kg) * item.quantidade for item in self._itens.values()),
            Decimal("0"),
        )

    def _calcular_descontos_detalhados(
        self,
        bruto_por_categoria: dict[CategoriaProduto, Decimal],
        subtotal_bruto: Decimal,
    ) -> tuple[list[DescontoAplicado], dict[CategoriaProduto, Decimal]]:
        """Calcula descontos por cupom e os aloca proporcionalmente por categoria."""
        if not self._cupons or subtotal_bruto <= Decimal("0.00"):
            return [], {categoria: Decimal("0.00") for categoria in bruto_por_categoria}

        restante = dict(bruto_por_categoria)
        cupons_especificos = [
            cupom for cupom in self._cupons.values() if cupom.categoria_elegivel is not None
        ]
        cupons_globais = [
            cupom for cupom in self._cupons.values() if cupom.categoria_elegivel is None
        ]

        desconto_por_cupom: dict[str, Decimal] = {}
        for cupom in [*cupons_especificos, *cupons_globais]:
            categorias = self._cupom_elegivel(cupom, bruto_por_categoria, subtotal_bruto)
            if not categorias:
                desconto_por_cupom[cupom.codigo] = Decimal("0.00")
                continue
            desconto_por_cupom[cupom.codigo] = self._aplicar_cupom_nas_categorias(
                cupom,
                categorias,
                bruto_por_categoria,
                restante,
            )

        descontos_discriminados = [
            DescontoAplicado(
                codigo=cupom.codigo,
                tipo=cupom.tipo,
                exclusivo=cupom.exclusivo,
                categoria_elegivel=cupom.categoria_elegivel,
                valor_desconto=_para_float(
                    desconto_por_cupom.get(cupom.codigo, Decimal("0.00"))
                ),
            )
            for cupom in self._cupons.values()
        ]
        desconto_por_categoria = {
            categoria: bruto_por_categoria[categoria] - restante[categoria]
            for categoria in bruto_por_categoria
        }
        return descontos_discriminados, desconto_por_categoria

    def _aplicar_cupom_nas_categorias(
        self,
        cupom: Cupom,
        categorias: list[CategoriaProduto],
        bruto_por_categoria: dict[CategoriaProduto, Decimal],
        restante: dict[CategoriaProduto, Decimal],
    ) -> Decimal:
        """Aplica um cupom às categorias elegíveis respeitando os saldos restantes."""
        base_bruta = sum((bruto_por_categoria[cat] for cat in categorias), Decimal("0.00"))
        if base_bruta <= Decimal("0.00"):
            return Decimal("0.00")

        if cupom.tipo == TipoDesconto.PERCENTUAL:
            valor_nominal = _arredondar(
                (base_bruta * _para_decimal(cupom.valor)) / Decimal("100")
            )
            pesos = {cat: bruto_por_categoria[cat] for cat in categorias}
            cotas = _distribuir_centavos(valor_nominal, pesos)
            total_aplicado = Decimal("0.00")
            for cat, cota in cotas.items():
                aplicado = min(cota, restante[cat])
                restante[cat] -= aplicado
                total_aplicado += aplicado
            return total_aplicado

        alvo = min(_arredondar(_para_decimal(cupom.valor)), base_bruta)
        total_aplicado = Decimal("0.00")
        pesos = {
            cat: bruto_por_categoria[cat]
            for cat in categorias
            if restante[cat] > Decimal("0.00")
        }

        while alvo > Decimal("0.00") and pesos:
            cotas = _distribuir_centavos(alvo, pesos)
            aplicado_rodada = Decimal("0.00")
            for cat, cota in cotas.items():
                aplicado = min(cota, restante[cat])
                restante[cat] -= aplicado
                aplicado_rodada += aplicado
            if aplicado_rodada == Decimal("0.00"):
                break
            total_aplicado += aplicado_rodada
            alvo -= aplicado_rodada
            pesos = {
                cat: restante[cat]
                for cat in categorias
                if restante[cat] > Decimal("0.00")
            }

        return total_aplicado

    def _calcular_impostos_detalhados(
        self,
        bruto_por_categoria: dict[CategoriaProduto, Decimal],
        desconto_por_categoria: dict[CategoriaProduto, Decimal],
    ) -> tuple[dict[CategoriaProduto, ImpostoCategoria], Decimal]:
        """Calcula impostos por categoria sobre a base líquida após descontos."""
        impostos: dict[CategoriaProduto, ImpostoCategoria] = {}
        imposto_total = Decimal("0.00")

        for categoria, valor_bruto in bruto_por_categoria.items():
            desconto_cat = desconto_por_categoria.get(categoria, Decimal("0.00"))
            base_calculo = max(Decimal("0.00"), valor_bruto - desconto_cat)
            aliquota = self._aliquotas_imposto[categoria]
            valor_imposto = _arredondar(base_calculo * _para_decimal(aliquota))
            imposto_total += valor_imposto

            impostos[categoria] = ImpostoCategoria(
                categoria=categoria,
                subtotal_bruto=_para_float(valor_bruto),
                desconto_proporcional=_para_float(desconto_cat),
                base_calculo=_para_float(base_calculo),
                aliquota=aliquota,
                valor_imposto=_para_float(valor_imposto),
            )

        return impostos, imposto_total

    def _calcular_frete_decimal(
        self,
        peso_total: Decimal,
        subtotal_liquido: Decimal,
        modalidade: ModalidadeFrete,
    ) -> Decimal:
        """Calcula o frete considerando peso, modalidade e valor líquido da compra."""
        if not self._itens or peso_total <= Decimal("0"):
            return Decimal("0.00")

        if (
            modalidade == ModalidadeFrete.PADRAO
            and subtotal_liquido >= self._valor_minimo_frete_gratis
        ):
            return Decimal("0.00")

        peso_limite_anterior = Decimal("0")
        for faixa in self._faixas_frete:
            if (
                faixa.peso_maximo_kg is None
                or peso_total <= _para_decimal(faixa.peso_maximo_kg)
            ):
                base = (
                    faixa.valor_padrao
                    if modalidade == ModalidadeFrete.PADRAO
                    else faixa.valor_expresso
                )
                adicional_kg = (
                    faixa.adicional_kg_padrao
                    if modalidade == ModalidadeFrete.PADRAO
                    else faixa.adicional_kg_expresso
                )
                excesso = max(Decimal("0"), peso_total - peso_limite_anterior)
                return _arredondar(
                    _para_decimal(base) + excesso * _para_decimal(adicional_kg)
                )
            peso_limite_anterior = _para_decimal(faixa.peso_maximo_kg)

        raise ErroCarrinho("Peso total excede a faixa máxima de frete configurada.")
