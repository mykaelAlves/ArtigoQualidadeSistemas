from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from enum import Enum
from typing import Any, Mapping, Optional, Sequence, Union


NumeroDecimal = Union[Decimal, int, float, str]

ZERO = Decimal("0.00")
CENTAVO = Decimal("0.01")
CEM = Decimal("100")


class CarrinhoError(Exception):
    """Exceção base para erros de domínio no carrinho de compras."""


class ValidacaoError(CarrinhoError, ValueError):
    """Erro de validação para parâmetros ou estados inválidos."""


class ItemNaoEncontradoError(CarrinhoError):
    """Lançada quando o produto informado não existe no carrinho."""


class ProdutoConflitanteError(CarrinhoError):
    """Lançada ao adicionar produto com mesmo ID e atributos divergentes."""


class CupomError(CarrinhoError):
    """Exceção base para violações de regras de cupons de desconto."""


class CupomDuplicadoError(CupomError):
    """Lançada ao tentar aplicar um código de cupom já presente no carrinho."""


class ConflitoCupomError(CupomError):
    """Lançada ao tentar combinar cupons exclusivos com outros cupons."""


class CupomNaoElegivelError(CupomError):
    """Lançada quando o carrinho não atende aos critérios do cupom."""


class CupomNaoEncontradoError(CupomError):
    """Lançada ao tentar remover um cupom não aplicado ao carrinho."""


class CategoriaProduto(str, Enum):
    """Categorias suportadas para produtos e tributação."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(str, Enum):
    """Modalidades de cálculo de desconto de cupom."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class TipoCumulatividade(str, Enum):
    """Política de combinação de cupons no mesmo carrinho."""

    EXCLUSIVO = "exclusivo"
    CUMULATIVO = "cumulativo"


class ModalidadeFrete(str, Enum):
    """Modalidades de entrega disponíveis no fechamento da compra."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"


def _converter_decimal(valor: NumeroDecimal, nome_campo: str) -> Decimal:
    """Converte entradas numéricas em Decimal finito, rejeitando booleanos."""
    if isinstance(valor, bool):
        raise ValidacaoError(f"O campo '{nome_campo}' não aceita valores booleanos.")
    try:
        if isinstance(valor, Decimal):
            resultado = valor
        elif isinstance(valor, int):
            resultado = Decimal(valor)
        elif isinstance(valor, float):
            resultado = Decimal(str(valor))
        elif isinstance(valor, str):
            texto = valor.strip()
            if not texto:
                raise ValidacaoError(f"O campo '{nome_campo}' não pode ser vazio.")
            resultado = Decimal(texto)
        else:
            raise ValidacaoError(
                f"Tipo inválido para '{nome_campo}': {type(valor).__name__}."
            )
    except InvalidOperation as exc:
        raise ValidacaoError(f"Valor numérico inválido para '{nome_campo}'.") from exc

    if not resultado.is_finite():
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser um número finito.")
    return resultado


def _validar_nao_negativo(valor: NumeroDecimal, nome_campo: str) -> Decimal:
    """Garante que o valor decimal seja maior ou igual a zero."""
    dec = _converter_decimal(valor, nome_campo)
    if dec < Decimal("0"):
        raise ValidacaoError(f"O campo '{nome_campo}' não pode ser negativo.")
    return dec


def _validar_positivo(valor: NumeroDecimal, nome_campo: str) -> Decimal:
    """Garante que o valor decimal seja estritamente maior que zero."""
    dec = _converter_decimal(valor, nome_campo)
    if dec <= Decimal("0"):
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser maior que zero.")
    return dec


def _validar_inteiro_positivo(valor: int, nome_campo: str) -> int:
    """Garante que o valor seja um inteiro estritamente positivo."""
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ValidacaoError(
            f"O campo '{nome_campo}' deve ser um número inteiro positivo."
        )
    return valor


def _validar_texto_obrigatorio(valor: str, nome_campo: str) -> str:
    """Garante que uma string não seja vazia após remoção de espaços."""
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser uma string não vazia.")
    return valor.strip()


def _quantizar_moeda(valor: Decimal) -> Decimal:
    """Arredonda valores monetários para duas casas decimais."""
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _distribuir_proporcionalmente(
    valor_total: Decimal,
    bases: Mapping[CategoriaProduto, Decimal],
) -> dict[CategoriaProduto, Decimal]:
    """Distribui um valor monetário proporcionalmente entre categorias sem perda de centavos."""
    resultado: dict[CategoriaProduto, Decimal] = {cat: ZERO for cat in bases}
    valor_alvo = _quantizar_moeda(valor_total)
    if valor_alvo <= ZERO:
        return resultado

    bases_positivas = {cat: base for cat, base in bases.items() if base > ZERO}
    total_base = sum(bases_positivas.values(), ZERO)
    if total_base <= ZERO:
        return resultado

    valor_alvo = min(valor_alvo, total_base)
    restos: list[tuple[Decimal, str, CategoriaProduto]] = []

    for cat, base in bases_positivas.items():
        exato = (valor_alvo * base) / total_base
        piso = exato.quantize(CENTAVO, rounding=ROUND_DOWN)
        resultado[cat] = piso
        restos.append((exato - piso, cat.value, cat))

    soma_pisos = sum(resultado.values(), ZERO)
    centavos_faltantes = int(
        ((valor_alvo - soma_pisos) / CENTAVO).to_integral_value(rounding=ROUND_HALF_UP)
    )

    # Método de maiores restos para garantir soma exata respeitando o limite de cada base.
    restos.sort(key=lambda item: (-item[0], item[1]))
    for _, _, cat in restos:
        if centavos_faltantes <= 0:
            break
        if resultado[cat] + CENTAVO <= bases_positivas[cat]:
            resultado[cat] += CENTAVO
            centavos_faltantes -= 1

    return resultado


@dataclass(frozen=True)
class Produto:
    """Representa um produto comercializável no catálogo."""

    id: str
    nome: str
    preco_unitario: Decimal
    categoria: CategoriaProduto
    peso_kg: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _validar_texto_obrigatorio(self.id, "id"))
        object.__setattr__(self, "nome", _validar_texto_obrigatorio(self.nome, "nome"))
        object.__setattr__(
            self,
            "preco_unitario",
            _validar_nao_negativo(self.preco_unitario, "preco_unitario"),
        )
        if not isinstance(self.categoria, CategoriaProduto):
            raise ValidacaoError(
                "O campo 'categoria' deve ser uma instância de CategoriaProduto."
            )
        object.__setattr__(
            self,
            "peso_kg",
            _validar_nao_negativo(self.peso_kg, "peso_kg"),
        )


@dataclass
class ItemCarrinho:
    """Item presente no carrinho associando produto e quantidade."""

    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValidacaoError("O campo 'produto' deve ser uma instância de Produto.")
        self.quantidade = _validar_inteiro_positivo(self.quantidade, "quantidade")

    @property
    def subtotal_bruto(self) -> Decimal:
        """Subtotal bruto do item (preço unitário multiplicado pela quantidade)."""
        return _quantizar_moeda(self.produto.preco_unitario * self.quantidade)

    @property
    def peso_total_kg(self) -> Decimal:
        """Peso total do item em quilogramas."""
        return self.produto.peso_kg * self.quantidade

    def atualizar_quantidade(self, nova_quantidade: int) -> None:
        """Atualiza a quantidade do item após validação."""
        self.quantidade = _validar_inteiro_positivo(nova_quantidade, "quantidade")


@dataclass(frozen=True)
class Cupom:
    """Representa um cupom de desconto com política de cumulatividade e elegibilidade."""

    codigo: str
    tipo_desconto: TipoDesconto
    valor: Decimal
    cumulatividade: TipoCumulatividade = TipoCumulatividade.CUMULATIVO
    valor_minimo_compra: Optional[Decimal] = None
    categoria_elegivel: Optional[CategoriaProduto] = None

    def __post_init__(self) -> None:
        codigo_norm = _validar_texto_obrigatorio(self.codigo, "codigo").upper()
        object.__setattr__(self, "codigo", codigo_norm)

        if not isinstance(self.tipo_desconto, TipoDesconto):
            raise ValidacaoError(
                "O campo 'tipo_desconto' deve ser uma instância de TipoDesconto."
            )
        if not isinstance(self.cumulatividade, TipoCumulatividade):
            raise ValidacaoError(
                "O campo 'cumulatividade' deve ser uma instância de TipoCumulatividade."
            )

        valor_dec = _validar_positivo(self.valor, "valor")
        if self.tipo_desconto == TipoDesconto.PERCENTUAL and valor_dec > CEM:
            raise ValidacaoError("Desconto percentual não pode ultrapassar 100%.")
        object.__setattr__(self, "valor", valor_dec)

        if self.valor_minimo_compra is not None:
            minimo_dec = _validar_nao_negativo(
                self.valor_minimo_compra, "valor_minimo_compra"
            )
            object.__setattr__(self, "valor_minimo_compra", minimo_dec)

        if self.categoria_elegivel is not None and not isinstance(
            self.categoria_elegivel, CategoriaProduto
        ):
            raise ValidacaoError(
                "O campo 'categoria_elegivel' deve ser CategoriaProduto ou None."
            )

    @property
    def exclusivo(self) -> bool:
        """Indica se o cupom é exclusivo (não combinável com outros cupons)."""
        return self.cumulatividade == TipoCumulatividade.EXCLUSIVO

    def calcular_valor_nominal(self, base_calculo: Decimal) -> Decimal:
        """Calcula o desconto nominal antes da limitação pelo saldo restante."""
        if base_calculo <= ZERO:
            return ZERO
        if self.tipo_desconto == TipoDesconto.PERCENTUAL:
            return _quantizar_moeda(base_calculo * self.valor / CEM)
        return _quantizar_moeda(self.valor)


@dataclass(frozen=True)
class FaixaPeso:
    """Faixa de peso utilizada para precificação de frete."""

    peso_max_kg: Optional[Decimal]
    valor_padrao: Decimal
    valor_expressa: Decimal
    adicional_por_kg_padrao: Decimal = Decimal("0")
    adicional_por_kg_expressa: Decimal = Decimal("0")

    def __post_init__(self) -> None:
        if self.peso_max_kg is not None:
            object.__setattr__(
                self, "peso_max_kg", _validar_positivo(self.peso_max_kg, "peso_max_kg")
            )
        object.__setattr__(
            self, "valor_padrao", _validar_nao_negativo(self.valor_padrao, "valor_padrao")
        )
        object.__setattr__(
            self,
            "valor_expressa",
            _validar_nao_negativo(self.valor_expressa, "valor_expressa"),
        )
        object.__setattr__(
            self,
            "adicional_por_kg_padrao",
            _validar_nao_negativo(self.adicional_por_kg_padrao, "adicional_por_kg_padrao"),
        )
        object.__setattr__(
            self,
            "adicional_por_kg_expressa",
            _validar_nao_negativo(
                self.adicional_por_kg_expressa, "adicional_por_kg_expressa"
            ),
        )


@dataclass(frozen=True)
class ResumoItem:
    """Representação consolidada de um item no resumo da compra."""

    produto_id: str
    nome: str
    categoria: CategoriaProduto
    quantidade: int
    preco_unitario: Decimal
    peso_unitario_kg: Decimal
    peso_total_kg: Decimal
    subtotal_bruto: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "produto_id": self.produto_id,
            "nome": self.nome,
            "categoria": self.categoria.value,
            "quantidade": self.quantidade,
            "preco_unitario": str(self.preco_unitario),
            "peso_unitario_kg": str(self.peso_unitario_kg),
            "peso_total_kg": str(self.peso_total_kg),
            "subtotal_bruto": str(self.subtotal_bruto),
        }


@dataclass(frozen=True)
class DescontoAplicado:
    """Detalhamento individual de um cupom aplicado no resumo."""

    codigo: str
    tipo_desconto: TipoDesconto
    cumulatividade: TipoCumulatividade
    categoria_elegivel: Optional[CategoriaProduto]
    valor_desconto: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "codigo": self.codigo,
            "tipo_desconto": self.tipo_desconto.value,
            "cumulatividade": self.cumulatividade.value,
            "categoria_elegivel": (
                self.categoria_elegivel.value if self.categoria_elegivel else None
            ),
            "valor_desconto": str(self.valor_desconto),
        }


@dataclass(frozen=True)
class ImpostoCategoria:
    """Detalhamento tributário por categoria de produto."""

    categoria: CategoriaProduto
    subtotal_bruto: Decimal
    desconto_proporcional: Decimal
    base_calculo: Decimal
    aliquota: Decimal
    valor_imposto: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "categoria": self.categoria.value,
            "subtotal_bruto": str(self.subtotal_bruto),
            "desconto_proporcional": str(self.desconto_proporcional),
            "base_calculo": str(self.base_calculo),
            "aliquota": str(self.aliquota),
            "valor_imposto": str(self.valor_imposto),
        }


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo estruturado completo do fechamento do carrinho."""

    itens: tuple[ResumoItem, ...]
    peso_total_kg: Decimal
    subtotal_bruto: Decimal
    descontos_discriminados: tuple[DescontoAplicado, ...]
    total_descontos: Decimal
    valor_liquido: Decimal
    impostos_por_categoria: tuple[ImpostoCategoria, ...]
    total_impostos: Decimal
    modalidade_frete: ModalidadeFrete
    frete_gratis: bool
    valor_frete: Decimal
    total_final: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "itens": [item.to_dict() for item in self.itens],
            "peso_total_kg": str(self.peso_total_kg),
            "subtotal_bruto": str(self.subtotal_bruto),
            "descontos_discriminados": [
                desc.to_dict() for desc in self.descontos_discriminados
            ],
            "total_descontos": str(self.total_descontos),
            "valor_liquido": str(self.valor_liquido),
            "impostos_por_categoria": [
                imp.to_dict() for imp in self.impostos_por_categoria
            ],
            "total_impostos": str(self.total_impostos),
            "modalidade_frete": self.modalidade_frete.value,
            "frete_gratis": self.frete_gratis,
            "valor_frete": str(self.valor_frete),
            "total_final": str(self.total_final),
        }


class CalculadoraDescontos:
    """Calcula descontos discriminados por cupom e os aloca por categoria."""

    def calcular(
        self,
        cupons: Sequence[Cupom],
        subtotal_por_categoria: Mapping[CategoriaProduto, Decimal],
    ) -> tuple[list[DescontoAplicado], dict[CategoriaProduto, Decimal]]:
        subtotal_bruto = sum(subtotal_por_categoria.values(), ZERO)
        restante_por_categoria: dict[CategoriaProduto, Decimal] = dict(
            subtotal_por_categoria
        )
        resultados_por_codigo: dict[str, DescontoAplicado] = {}

        # Cupons por categoria reduzem primeiro suas categorias específicas.
        for cupom in cupons:
            if cupom.categoria_elegivel is None:
                continue
            valor_efetivo = self._aplicar_cupom_categoria(
                cupom, subtotal_bruto, subtotal_por_categoria, restante_por_categoria
            )
            resultados_por_codigo[cupom.codigo] = DescontoAplicado(
                codigo=cupom.codigo,
                tipo_desconto=cupom.tipo_desconto,
                cumulatividade=cupom.cumulatividade,
                categoria_elegivel=cupom.categoria_elegivel,
                valor_desconto=valor_efetivo,
            )

        # Cupons globais reduzem proporcionalmente o saldo restante de todas as categorias.
        for cupom in cupons:
            if cupom.categoria_elegivel is not None:
                continue
            valor_efetivo = self._aplicar_cupom_global(
                cupom, subtotal_bruto, restante_por_categoria
            )
            resultados_por_codigo[cupom.codigo] = DescontoAplicado(
                codigo=cupom.codigo,
                tipo_desconto=cupom.tipo_desconto,
                cumulatividade=cupom.cumulatividade,
                categoria_elegivel=None,
                valor_desconto=valor_efetivo,
            )

        descontos_discriminados = [
            resultados_por_codigo[cupom.codigo] for cupom in cupons
        ]
        desconto_por_categoria = {
            cat: subtotal_por_categoria[cat] - restante_por_categoria[cat]
            for cat in subtotal_por_categoria
        }
        return descontos_discriminados, desconto_por_categoria

    def _cupom_atende_minimo(self, cupom: Cupom, subtotal_bruto: Decimal) -> bool:
        if cupom.valor_minimo_compra is None:
            return True
        return subtotal_bruto >= cupom.valor_minimo_compra

    def _aplicar_cupom_categoria(
        self,
        cupom: Cupom,
        subtotal_bruto: Decimal,
        subtotal_por_categoria: Mapping[CategoriaProduto, Decimal],
        restante_por_categoria: dict[CategoriaProduto, Decimal],
    ) -> Decimal:
        categoria = cupom.categoria_elegivel
        if categoria is None or categoria not in restante_por_categoria:
            return ZERO
        if not self._cupom_atende_minimo(cupom, subtotal_bruto):
            return ZERO

        disponivel = restante_por_categoria[categoria]
        if disponivel <= ZERO:
            return ZERO

        nominal = cupom.calcular_valor_nominal(subtotal_por_categoria[categoria])
        efetivo = min(nominal, disponivel)
        restante_por_categoria[categoria] = disponivel - efetivo
        return efetivo

    def _aplicar_cupom_global(
        self,
        cupom: Cupom,
        subtotal_bruto: Decimal,
        restante_por_categoria: dict[CategoriaProduto, Decimal],
    ) -> Decimal:
        if not self._cupom_atende_minimo(cupom, subtotal_bruto):
            return ZERO

        restante_global = sum(restante_por_categoria.values(), ZERO)
        if restante_global <= ZERO:
            return ZERO

        nominal = cupom.calcular_valor_nominal(subtotal_bruto)
        efetivo = min(nominal, restante_global)
        distribuicao = _distribuir_proporcionalmente(efetivo, restante_por_categoria)

        for cat, desconto_cat in distribuicao.items():
            restante_por_categoria[cat] -= desconto_cat

        return efetivo


class CalculadoraFrete:
    """Calcula o frete com base em faixas de peso, modalidade e valor líquido."""

    VALOR_MINIMO_FRETE_GRATIS_PADRAO = Decimal("200.00")
    FAIXAS_PADRAO: tuple[FaixaPeso, ...] = (
        FaixaPeso(
            peso_max_kg=Decimal("1.0"),
            valor_padrao=Decimal("12.00"),
            valor_expressa=Decimal("25.00"),
        ),
        FaixaPeso(
            peso_max_kg=Decimal("5.0"),
            valor_padrao=Decimal("22.00"),
            valor_expressa=Decimal("45.00"),
        ),
        FaixaPeso(
            peso_max_kg=Decimal("10.0"),
            valor_padrao=Decimal("35.00"),
            valor_expressa=Decimal("70.00"),
        ),
        FaixaPeso(
            peso_max_kg=None,
            valor_padrao=Decimal("50.00"),
            valor_expressa=Decimal("95.00"),
            adicional_por_kg_padrao=Decimal("4.00"),
            adicional_por_kg_expressa=Decimal("8.00"),
        ),
    )

    def __init__(
        self,
        valor_minimo_frete_gratis: NumeroDecimal = VALOR_MINIMO_FRETE_GRATIS_PADRAO,
        faixas_peso: Optional[Sequence[FaixaPeso]] = None,
    ) -> None:
        self.valor_minimo_frete_gratis = _validar_nao_negativo(
            valor_minimo_frete_gratis, "valor_minimo_frete_gratis"
        )
        faixas = tuple(faixas_peso) if faixas_peso is not None else self.FAIXAS_PADRAO
        self._validar_faixas(faixas)
        self.faixas_peso = faixas

    def _validar_faixas(self, faixas: tuple[FaixaPeso, ...]) -> None:
        if not faixas:
            raise ValidacaoError("É necessário configurar ao menos uma faixa de peso.")

        limite_anterior: Optional[Decimal] = None
        encontrou_ilimitada = False

        for faixa in faixas:
            if not isinstance(faixa, FaixaPeso):
                raise ValidacaoError("Todas as faixas devem ser instâncias de FaixaPeso.")
            if encontrou_ilimitada:
                raise ValidacaoError(
                    "A faixa de peso sem limite máximo deve ser a última da tabela."
                )
            if faixa.peso_max_kg is None:
                encontrou_ilimitada = True
                continue
            if limite_anterior is not None and faixa.peso_max_kg <= limite_anterior:
                raise ValidacaoError(
                    "Os limites de peso das faixas devem estar em ordem estritamente crescente."
                )
            limite_anterior = faixa.peso_max_kg

    def calcular(
        self,
        peso_total_kg: Decimal,
        modalidade: ModalidadeFrete,
        valor_liquido: Decimal,
        possui_itens: bool,
    ) -> tuple[Decimal, bool]:
        """Retorna (valor_frete, frete_gratis) conforme regras vigentes."""
        if not isinstance(modalidade, ModalidadeFrete):
            raise ValidacaoError(
                "A modalidade de frete deve ser uma instância de ModalidadeFrete."
            )
        if not possui_itens:
            return ZERO, False

        if (
            modalidade == ModalidadeFrete.PADRAO
            and valor_liquido >= self.valor_minimo_frete_gratis
        ):
            return ZERO, True

        limite_anterior = Decimal("0")
        for faixa in self.faixas_peso:
            if faixa.peso_max_kg is None or peso_total_kg <= faixa.peso_max_kg:
                if modalidade == ModalidadeFrete.PADRAO:
                    base = faixa.valor_padrao
                    adicional = faixa.adicional_por_kg_padrao
                else:
                    base = faixa.valor_expressa
                    adicional = faixa.adicional_por_kg_expressa

                excedente = (
                    max(Decimal("0"), peso_total_kg - limite_anterior)
                    if faixa.peso_max_kg is None
                    else Decimal("0")
                )
                return _quantizar_moeda(base + excedente * adicional), False

            limite_anterior = faixa.peso_max_kg

        raise ValidacaoError(
            f"Nenhuma faixa de frete configurada suporta o peso total de {peso_total_kg} kg."
        )


class CalculadoraImpostos:
    """Calcula impostos discriminados por categoria considerando descontos proporcionais."""

    ALIQUOTAS_PADRAO: dict[CategoriaProduto, Decimal] = {
        CategoriaProduto.ALIMENTOS: Decimal("0.07"),
        CategoriaProduto.VESTUARIO: Decimal("0.12"),
        CategoriaProduto.ELETRONICOS: Decimal("0.18"),
        CategoriaProduto.LIVROS: Decimal("0.00"),
    }

    def __init__(
        self,
        aliquotas_por_categoria: Optional[Mapping[CategoriaProduto, NumeroDecimal]] = None,
    ) -> None:
        aliquotas = dict(self.ALIQUOTAS_PADRAO)
        if aliquotas_por_categoria is not None:
            for categoria, aliquota in aliquotas_por_categoria.items():
                if not isinstance(categoria, CategoriaProduto):
                    raise ValidacaoError(
                        "As chaves das alíquotas devem ser instâncias de CategoriaProduto."
                    )
                aliquota_dec = _validar_nao_negativo(
                    aliquota, f"aliquota[{categoria.value}]"
                )
                if aliquota_dec > Decimal("1"):
                    raise ValidacaoError(
                        f"A alíquota para '{categoria.value}' deve estar entre 0 e 1."
                    )
                aliquotas[categoria] = aliquota_dec
        self.aliquotas_por_categoria = aliquotas

    def calcular(
        self,
        subtotal_por_categoria: Mapping[CategoriaProduto, Decimal],
        desconto_por_categoria: Mapping[CategoriaProduto, Decimal],
    ) -> tuple[list[ImpostoCategoria], Decimal]:
        """Retorna os impostos discriminados por categoria e o total tributário."""
        impostos: list[ImpostoCategoria] = []
        total_impostos = ZERO

        for categoria in CategoriaProduto:
            if categoria not in subtotal_por_categoria:
                continue

            subtotal_cat = subtotal_por_categoria[categoria]
            desconto_cat = desconto_por_categoria.get(categoria, ZERO)
            base_calculo = max(ZERO, subtotal_cat - desconto_cat)
            aliquota = self.aliquotas_por_categoria[categoria]
            valor_imposto = _quantizar_moeda(base_calculo * aliquota)

            impostos.append(
                ImpostoCategoria(
                    categoria=categoria,
                    subtotal_bruto=subtotal_cat,
                    desconto_proporcional=desconto_cat,
                    base_calculo=base_calculo,
                    aliquota=aliquota,
                    valor_imposto=valor_imposto,
                )
            )
            total_impostos += valor_imposto

        return impostos, _quantizar_moeda(total_impostos)


class CarrinhoCompras:
    """Gerencia itens, cupons, cálculo de frete, tributação e resumo do checkout."""

    def __init__(
        self,
        calculadora_frete: Optional[CalculadoraFrete] = None,
        calculadora_impostos: Optional[CalculadoraImpostos] = None,
        calculadora_descontos: Optional[CalculadoraDescontos] = None,
    ) -> None:
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: dict[str, Cupom] = {}
        self._calculadora_frete = calculadora_frete or CalculadoraFrete()
        self._calculadora_impostos = calculadora_impostos or CalculadoraImpostos()
        self._calculadora_descontos = calculadora_descontos or CalculadoraDescontos()

    @property
    def itens(self) -> tuple[ItemCarrinho, ...]:
        """Retorna uma cópia imutável dos itens atualmente no carrinho."""
        return tuple(
            ItemCarrinho(produto=item.produto, quantidade=item.quantidade)
            for item in self._itens.values()
        )

    @property
    def cupons(self) -> tuple[Cupom, ...]:
        """Retorna os cupons atualmente aplicados ao carrinho."""
        return tuple(self._cupons.values())

    @property
    def vazio(self) -> bool:
        """Indica se o carrinho não possui itens."""
        return len(self._itens) == 0

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        """Adiciona um produto ao carrinho ou acumula quantidade se já existente."""
        if not isinstance(produto, Produto):
            raise ValidacaoError("O campo 'produto' deve ser uma instância de Produto.")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")

        if produto.id in self._itens:
            item_existente = self._itens[produto.id]
            if item_existente.produto != produto:
                raise ProdutoConflitanteError(
                    f"Já existe um produto com ID '{produto.id}' e especificações diferentes no carrinho."
                )
            item_existente.atualizar_quantidade(item_existente.quantidade + qtd)
            return ItemCarrinho(
                produto=item_existente.produto, quantidade=item_existente.quantidade
            )

        novo_item = ItemCarrinho(produto=produto, quantidade=qtd)
        self._itens[produto.id] = novo_item
        return ItemCarrinho(produto=novo_item.produto, quantidade=novo_item.quantidade)

    def atualizar_quantidade(self, produto_id: str, quantidade: int) -> ItemCarrinho:
        """Atualiza a quantidade de um item existente no carrinho."""
        codigo = _validar_texto_obrigatorio(produto_id, "produto_id")
        if codigo not in self._itens:
            raise ItemNaoEncontradoError(
                f"Produto '{codigo}' não encontrado no carrinho."
            )
        item = self._itens[codigo]
        item.atualizar_quantidade(quantidade)
        return ItemCarrinho(produto=item.produto, quantidade=item.quantidade)

    def remover_item(self, produto_id: str) -> ItemCarrinho:
        """Remove um item do carrinho pelo identificador do produto."""
        codigo = _validar_texto_obrigatorio(produto_id, "produto_id")
        if codigo not in self._itens:
            raise ItemNaoEncontradoError(
                f"Produto '{codigo}' não encontrado no carrinho."
            )
        return self._itens.pop(codigo)

    def obter_item(self, produto_id: str) -> ItemCarrinho:
        """Retorna uma cópia do item correspondente ao ID informado."""
        codigo = _validar_texto_obrigatorio(produto_id, "produto_id")
        if codigo not in self._itens:
            raise ItemNaoEncontradoError(
                f"Produto '{codigo}' não encontrado no carrinho."
            )
        item = self._itens[codigo]
        return ItemCarrinho(produto=item.produto, quantidade=item.quantidade)

    def limpar_itens(self) -> None:
        """Remove todos os itens do carrinho."""
        self._itens.clear()

    def aplicar_cupom(self, cupom: Cupom) -> None:
        """Valida e aplica um cupom de desconto ao carrinho."""
        if not isinstance(cupom, Cupom):
            raise ValidacaoError("O campo 'cupom' deve ser uma instância de Cupom.")

        if cupom.codigo in self._cupons:
            raise CupomDuplicadoError(
                f"O cupom '{cupom.codigo}' já foi aplicado ao carrinho."
            )

        if any(existente.exclusivo for existente in self._cupons.values()):
            raise ConflitoCupomError(
                "Não é possível adicionar novos cupons enquanto houver um cupom exclusivo ativo."
            )

        if cupom.exclusivo and self._cupons:
            raise ConflitoCupomError(
                f"O cupom exclusivo '{cupom.codigo}' não pode ser combinado com outros cupons."
            )

        subtotal_bruto = self.calcular_subtotal_bruto()
        if (
            cupom.valor_minimo_compra is not None
            and subtotal_bruto < cupom.valor_minimo_compra
        ):
            raise CupomNaoElegivelError(
                f"O cupom '{cupom.codigo}' exige compra mínima de R$ {cupom.valor_minimo_compra}."
            )

        if cupom.categoria_elegivel is not None and not any(
            item.produto.categoria == cupom.categoria_elegivel
            for item in self._itens.values()
        ):
            raise CupomNaoElegivelError(
                f"O cupom '{cupom.codigo}' requer ao menos um item da categoria "
                f"'{cupom.categoria_elegivel.value}' no carrinho."
            )

        self._cupons[cupom.codigo] = cupom

    def remover_cupom(self, codigo: str) -> Cupom:
        """Remove um cupom aplicado pelo código."""
        codigo_norm = _validar_texto_obrigatorio(codigo, "codigo").upper()
        if codigo_norm not in self._cupons:
            raise CupomNaoEncontradoError(
                f"Cupom '{codigo_norm}' não está aplicado ao carrinho."
            )
        return self._cupons.pop(codigo_norm)

    def limpar_cupons(self) -> None:
        """Remove todos os cupons aplicados."""
        self._cupons.clear()

    def calcular_subtotal_bruto(self) -> Decimal:
        """Calcula a soma bruta de todos os itens presentes no carrinho."""
        return _quantizar_moeda(
            sum((item.subtotal_bruto for item in self._itens.values()), ZERO)
        )

    def calcular_peso_total_kg(self) -> Decimal:
        """Calcula o peso total em quilogramas dos itens do carrinho."""
        return sum((item.peso_total_kg for item in self._itens.values()), Decimal("0"))

    def calcular_subtotal_por_categoria(self) -> dict[CategoriaProduto, Decimal]:
        """Agrupa os subtotais brutos por categoria presente no carrinho."""
        totais: dict[CategoriaProduto, Decimal] = {}
        for item in self._itens.values():
            cat = item.produto.categoria
            totais[cat] = totais.get(cat, ZERO) + item.subtotal_bruto
        return totais

    def gerar_resumo(
        self, modalidade_frete: ModalidadeFrete = ModalidadeFrete.PADRAO
    ) -> ResumoCompra:
        """Calcula descontos, impostos, frete e retorna o resumo estruturado da compra."""
        if not isinstance(modalidade_frete, ModalidadeFrete):
            raise ValidacaoError(
                "A modalidade de frete deve ser uma instância de ModalidadeFrete."
            )

        itens_resumo = tuple(
            ResumoItem(
                produto_id=item.produto.id,
                nome=item.produto.nome,
                categoria=item.produto.categoria,
                quantidade=item.quantidade,
                preco_unitario=item.produto.preco_unitario,
                peso_unitario_kg=item.produto.peso_kg,
                peso_total_kg=item.peso_total_kg,
                subtotal_bruto=item.subtotal_bruto,
            )
            for item in self._itens.values()
        )

        subtotal_por_categoria = self.calcular_subtotal_por_categoria()
        subtotal_bruto = sum(subtotal_por_categoria.values(), ZERO)
        peso_total_kg = self.calcular_peso_total_kg()

        descontos_discriminados, desconto_por_categoria = (
            self._calculadora_descontos.calcular(
                tuple(self._cupons.values()), subtotal_por_categoria
            )
        )
        total_descontos = _quantizar_moeda(
            sum((desc.valor_desconto for desc in descontos_discriminados), ZERO)
        )
        valor_liquido = max(ZERO, subtotal_bruto - total_descontos)

        impostos_por_categoria, total_impostos = self._calculadora_impostos.calcular(
            subtotal_por_categoria, desconto_por_categoria
        )

        valor_frete, frete_gratis = self._calculadora_frete.calcular(
            peso_total_kg=peso_total_kg,
            modalidade=modalidade_frete,
            valor_liquido=valor_liquido,
            possui_itens=not self.vazio,
        )

        total_final = _quantizar_moeda(valor_liquido + total_impostos + valor_frete)

        return ResumoCompra(
            itens=itens_resumo,
            peso_total_kg=peso_total_kg,
            subtotal_bruto=subtotal_bruto,
            descontos_discriminados=tuple(descontos_discriminados),
            total_descontos=total_descontos,
            valor_liquido=valor_liquido,
            impostos_por_categoria=tuple(impostos_por_categoria),
            total_impostos=total_impostos,
            modalidade_frete=modalidade_frete,
            frete_gratis=frete_gratis,
            valor_frete=valor_frete,
            total_final=total_final,
        )


if __name__ == "__main__":
    carrinho = CarrinhoCompras()

    livro = Produto(
        id="LIV-001",
        nome="Arquitetura Limpa",
        preco_unitario=Decimal("100.00"),
        categoria=CategoriaProduto.LIVROS,
        peso_kg=Decimal("0.6"),
    )
    teclado = Produto(
        id="ELE-002",
        nome="Teclado Mecânico",
        preco_unitario=Decimal("200.00"),
        categoria=CategoriaProduto.ELETRONICOS,
        peso_kg=Decimal("1.1"),
    )

    carrinho.adicionar_item(livro, 1)
    carrinho.adicionar_item(teclado, 1)

    carrinho.aplicar_cupom(
        Cupom(
            codigo="TECH10",
            tipo_desconto=TipoDesconto.PERCENTUAL,
            valor=Decimal("10"),
            cumulatividade=TipoCumulatividade.CUMULATIVO,
            categoria_elegivel=CategoriaProduto.ELETRONICOS,
        )
    )
    carrinho.aplicar_cupom(
        Cupom(
            codigo="BEMVINDO28",
            tipo_desconto=TipoDesconto.VALOR_FIXO,
            valor=Decimal("28.00"),
            cumulatividade=TipoCumulatividade.CUMULATIVO,
            valor_minimo_compra=Decimal("150.00"),
        )
    )

    resumo = carrinho.gerar_resumo(ModalidadeFrete.PADRAO)
    print(f"Subtotal bruto: R$ {resumo.subtotal_bruto}")
    print(f"Total descontos: R$ {resumo.total_descontos}")
    print(f"Valor líquido: R$ {resumo.valor_liquido}")
    print(f"Total impostos: R$ {resumo.total_impostos}")
    print(f"Frete ({resumo.modalidade_frete.value}): R$ {resumo.valor_frete} (grátis={resumo.frete_gratis})")
    print(f"Total final: R$ {resumo.total_final}")
