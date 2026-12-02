"""Sistema de Carrinho de Compras em Python 3 usando apenas a biblioteca padrão."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import math
from types import MappingProxyType
from typing import Any, Mapping, Sequence
import unicodedata

CENTAVO = Decimal("0.01")
ZERO_MOEDA = Decimal("0.00")


class ErroCarrinho(Exception):
    """Exceção base para erros do domínio do carrinho de compras."""


class ValidacaoError(ErroCarrinho, ValueError):
    """Lançada quando dados ou regras de validação são violados."""


class ItemNaoEncontradoError(ErroCarrinho, KeyError):
    """Lançada quando um item solicitado não está presente no carrinho."""

    def __str__(self) -> str:
        return Exception.__str__(self)


class ErroCupom(ErroCarrinho, ValueError):
    """Exceção base para erros relacionados a cupons de desconto."""


class CupomDuplicadoError(ErroCupom):
    """Lançada ao tentar aplicar um cupom com código já aplicado ao carrinho."""


class ConflitoCupomError(ErroCupom):
    """Lançada ao tentar combinar cupom exclusivo com qualquer outro cupom."""


class CupomNaoAplicavelError(ErroCupom):
    """Lançada quando o carrinho não atende aos critérios de elegibilidade do cupom."""


class CupomNaoEncontradoError(ErroCarrinho, KeyError):
    """Lançada ao tentar remover um cupom que não está aplicado ao carrinho."""

    def __str__(self) -> str:
        return Exception.__str__(self)


class CategoriaProduto(str, Enum):
    """Categorias padrão de produtos suportadas pelo sistema."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"
    OUTROS = "outros"

    def __str__(self) -> str:
        return self.value


class TipoDesconto(str, Enum):
    """Tipos de cálculo de desconto suportados por cupons."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"

    def __str__(self) -> str:
        return self.value


class ModalidadeFrete(str, Enum):
    """Modalidades de entrega disponíveis para cálculo de frete."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"

    def __str__(self) -> str:
        return self.value


def _remover_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(ch for ch in normalizado if not unicodedata.combining(ch))


def _normalizar_texto_obrigatorio(valor: str, nome: str) -> str:
    if not isinstance(valor, str):
        raise ValidacaoError(f"{nome} deve ser uma string.")
    texto = valor.strip()
    if not texto:
        raise ValidacaoError(f"{nome} não pode ser vazio.")
    return texto


def _normalizar_categoria(categoria: CategoriaProduto | str) -> CategoriaProduto | str:
    if isinstance(categoria, CategoriaProduto):
        return categoria
    if not isinstance(categoria, str):
        raise ValidacaoError("A categoria deve ser uma string ou CategoriaProduto.")
    chave = _remover_acentos(categoria.strip().lower())
    if not chave:
        raise ValidacaoError("A categoria do produto não pode ser vazia.")
    for membro in CategoriaProduto:
        if membro.value == chave:
            return membro
    return chave


def _normalizar_tipo_desconto(tipo: TipoDesconto | str) -> TipoDesconto:
    if isinstance(tipo, TipoDesconto):
        return tipo
    if not isinstance(tipo, str):
        raise ValidacaoError("O tipo de desconto deve ser TipoDesconto ou string.")
    chave = _remover_acentos(tipo.strip().lower())
    for membro in TipoDesconto:
        if membro.value == chave:
            return membro
    raise ValidacaoError(f"Tipo de desconto inválido: {tipo!r}.")


def _normalizar_modalidade_frete(modalidade: ModalidadeFrete | str) -> ModalidadeFrete:
    if isinstance(modalidade, ModalidadeFrete):
        return modalidade
    if not isinstance(modalidade, str):
        raise ValidacaoError("A modalidade de frete deve ser ModalidadeFrete ou string.")
    chave = _remover_acentos(modalidade.strip().lower())
    for membro in ModalidadeFrete:
        if membro.value == chave:
            return membro
    raise ValidacaoError(f"Modalidade de frete inválida: {modalidade!r}.")


def _converter_decimal(valor: Decimal | int | float | str, nome: str) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoError(f"{nome} não pode ser booleano.")
    if isinstance(valor, Decimal):
        dec = valor
    elif isinstance(valor, int):
        dec = Decimal(valor)
    elif isinstance(valor, float):
        if not math.isfinite(valor):
            raise ValidacaoError(f"{nome} deve ser um número finito.")
        dec = Decimal(str(valor))
    elif isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            raise ValidacaoError(f"{nome} não pode ser vazio.")
        try:
            dec = Decimal(texto)
        except InvalidOperation as exc:
            raise ValidacaoError(f"{nome} possui valor numérico inválido: {valor!r}.") from exc
    else:
        raise ValidacaoError(f"{nome} deve ser um valor numérico válido.")

    if not dec.is_finite():
        raise ValidacaoError(f"{nome} deve ser um número finito.")
    return dec


def _validar_inteiro_positivo(valor: int, nome: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValidacaoError(f"{nome} deve ser um número inteiro positivo.")
    if valor <= 0:
        raise ValidacaoError(f"{nome} deve ser maior que zero.")
    return valor


def _quantizar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _para_centavos(valor: Decimal) -> int:
    return int((_quantizar_moeda(valor) * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _de_centavos(centavos: int) -> Decimal:
    return (Decimal(centavos) / Decimal(100)).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _distribuir_centavos_com_limite(
    total_centavos: int,
    pesos: Sequence[int],
    limites: Sequence[int],
) -> list[int]:
    """Distribui centavos proporcionalmente aos pesos respeitando o limite máximo de cada item."""
    quantidade = len(limites)
    alocado = [0] * quantidade
    if total_centavos <= 0 or quantidade == 0:
        return alocado

    restante = min(total_centavos, sum(limites))
    while restante > 0:
        ativos = [i for i in range(quantidade) if alocado[i] < limites[i] and pesos[i] > 0]
        if not ativos:
            ativos = [i for i in range(quantidade) if alocado[i] < limites[i]]
            if not ativos:
                break
            pesos_ativos = {i: 1 for i in ativos}
        else:
            pesos_ativos = {i: pesos[i] for i in ativos}

        soma_pesos = sum(pesos_ativos.values())
        distribuido_rodada = 0
        sobras: list[tuple[int, int]] = []
        saturado = False

        for i in ativos:
            disponivel = limites[i] - alocado[i]
            numerador = restante * pesos_ativos[i]
            cota = numerador // soma_pesos
            resto = numerador % soma_pesos
            if cota >= disponivel:
                alocado[i] += disponivel
                distribuido_rodada += disponivel
                saturado = True
            else:
                alocado[i] += cota
                distribuido_rodada += cota
                sobras.append((resto, i))

        restante -= distribuido_rodada
        if restante > 0 and not saturado:
            sobras.sort(key=lambda par: (-par[0], par[1]))
            for _, i in sobras:
                if restante == 0:
                    break
                if alocado[i] < limites[i]:
                    alocado[i] += 1
                    restante -= 1

    return alocado


@dataclass(frozen=True)
class Produto:
    """Representa um produto disponível para compra no carrinho."""

    id: str
    nome: str
    preco_unitario: Decimal
    categoria: CategoriaProduto | str
    peso_kg: Decimal

    def __post_init__(self) -> None:
        id_norm = _normalizar_texto_obrigatorio(self.id, "Identificador do produto")
        nome_norm = _normalizar_texto_obrigatorio(self.nome, "Nome do produto")
        preco = _converter_decimal(self.preco_unitario, "Preço unitário")
        if preco < Decimal("0"):
            raise ValidacaoError("O preço unitário não pode ser negativo.")
        if preco.as_tuple().exponent > -2:
            preco = _quantizar_moeda(preco)

        peso = _converter_decimal(self.peso_kg, "Peso em quilogramas")
        if peso < Decimal("0"):
            raise ValidacaoError("O peso em quilogramas não pode ser negativo.")

        categoria_norm = _normalizar_categoria(self.categoria)

        object.__setattr__(self, "id", id_norm)
        object.__setattr__(self, "nome", nome_norm)
        object.__setattr__(self, "preco_unitario", preco)
        object.__setattr__(self, "categoria", categoria_norm)
        object.__setattr__(self, "peso_kg", peso)


@dataclass(frozen=True)
class ItemCarrinho:
    """Representa um produto e sua respectiva quantidade no carrinho."""

    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValidacaoError("O item deve referenciar uma instância válida de Produto.")
        qtd = _validar_inteiro_positivo(self.quantidade, "Quantidade")
        object.__setattr__(self, "quantidade", qtd)

    @property
    def subtotal_bruto(self) -> Decimal:
        """Retorna o subtotal bruto do item arredondado para duas casas decimais."""
        return _quantizar_moeda(self.produto.preco_unitario * self.quantidade)

    @property
    def peso_total_kg(self) -> Decimal:
        """Retorna o peso total do item (peso unitário multiplicado pela quantidade)."""
        return self.produto.peso_kg * self.quantidade


@dataclass(frozen=True)
class Cupom:
    """Modela um cupom de desconto percentual ou de valor fixo."""

    codigo: str
    tipo: TipoDesconto | str
    valor: Decimal
    exclusivo: bool = False
    valor_minimo: Decimal | None = None
    categoria_elegivel: CategoriaProduto | str | None = None
    descricao: str = ""

    def __post_init__(self) -> None:
        codigo_norm = _normalizar_texto_obrigatorio(self.codigo, "Código do cupom").upper()
        tipo_norm = _normalizar_tipo_desconto(self.tipo)
        valor_dec = _converter_decimal(self.valor, "Valor do cupom")
        if valor_dec <= Decimal("0"):
            raise ValidacaoError("O valor do cupom deve ser maior que zero.")
        if tipo_norm == TipoDesconto.PERCENTUAL and valor_dec > Decimal("100"):
            raise ValidacaoError("Cupom percentual não pode ser superior a 100%.")
        if not isinstance(self.exclusivo, bool):
            raise ValidacaoError("O indicador 'exclusivo' deve ser booleano.")

        valor_min_norm: Decimal | None = None
        if self.valor_minimo is not None:
            valor_min_norm = _converter_decimal(self.valor_minimo, "Valor mínimo do cupom")
            if valor_min_norm < Decimal("0"):
                raise ValidacaoError("O valor mínimo do cupom não pode ser negativo.")
            valor_min_norm = _quantizar_moeda(valor_min_norm)

        cat_norm: CategoriaProduto | str | None = None
        if self.categoria_elegivel is not None:
            cat_norm = _normalizar_categoria(self.categoria_elegivel)

        if not isinstance(self.descricao, str):
            raise ValidacaoError("A descrição do cupom deve ser uma string.")

        object.__setattr__(self, "codigo", codigo_norm)
        object.__setattr__(self, "tipo", tipo_norm)
        object.__setattr__(self, "valor", valor_dec)
        object.__setattr__(self, "valor_minimo", valor_min_norm)
        object.__setattr__(self, "categoria_elegivel", cat_norm)
        object.__setattr__(self, "descricao", self.descricao.strip())

    @property
    def cumulativo(self) -> bool:
        """Indica se o cupom pode ser combinado com outros cupons cumulativos."""
        return not self.exclusivo


@dataclass(frozen=True)
class FaixaPeso:
    """Define o valor do frete por modalidade até um limite máximo de peso."""

    peso_maximo_kg: Decimal | None
    valor_padrao: Decimal
    valor_expressa: Decimal

    def __post_init__(self) -> None:
        peso_max: Decimal | None = None
        if self.peso_maximo_kg is not None:
            peso_max = _converter_decimal(self.peso_maximo_kg, "Peso máximo da faixa")
            if peso_max <= Decimal("0"):
                raise ValidacaoError("O peso máximo da faixa deve ser maior que zero.")

        val_padrao = _quantizar_moeda(_converter_decimal(self.valor_padrao, "Valor frete padrão"))
        val_expressa = _quantizar_moeda(
            _converter_decimal(self.valor_expressa, "Valor frete expresso")
        )
        if val_padrao < ZERO_MOEDA or val_expressa < ZERO_MOEDA:
            raise ValidacaoError("Os valores de frete da faixa não podem ser negativos.")

        object.__setattr__(self, "peso_maximo_kg", peso_max)
        object.__setattr__(self, "valor_padrao", val_padrao)
        object.__setattr__(self, "valor_expressa", val_expressa)


class CalculadoraFrete:
    """Calcula o valor do frete considerando peso, modalidade e valor líquido da compra."""

    FAIXAS_PADRAO: tuple[FaixaPeso, ...] = (
        FaixaPeso(Decimal("1.0"), Decimal("12.00"), Decimal("25.00")),
        FaixaPeso(Decimal("5.0"), Decimal("20.00"), Decimal("40.00")),
        FaixaPeso(Decimal("10.0"), Decimal("35.00"), Decimal("65.00")),
        FaixaPeso(Decimal("20.0"), Decimal("55.00"), Decimal("95.00")),
    )

    def __init__(
        self,
        faixas_peso: Sequence[FaixaPeso] | None = None,
        valor_minimo_frete_gratis: Decimal | int | float | str = Decimal("200.00"),
        adicional_kg_excedente_padrao: Decimal | int | float | str = Decimal("3.00"),
        adicional_kg_excedente_expressa: Decimal | int | float | str = Decimal("6.00"),
        incluir_limite_minimo: bool = True,
    ) -> None:
        faixas = tuple(self.FAIXAS_PADRAO if faixas_peso is None else faixas_peso)
        if not faixas:
            raise ValidacaoError("É necessário configurar ao menos uma faixa de peso.")

        limite_anterior: Decimal | None = None
        for indice, faixa in enumerate(faixas):
            if not isinstance(faixa, FaixaPeso):
                raise ValidacaoError("Todos os itens de faixas_peso devem ser FaixaPeso.")
            if faixa.peso_maximo_kg is None:
                if indice != len(faixas) - 1:
                    raise ValidacaoError(
                        "A faixa de peso ilimitada (None) deve ser apenas a última faixa."
                    )
            else:
                if limite_anterior is not None and faixa.peso_maximo_kg <= limite_anterior:
                    raise ValidacaoError(
                        "As faixas de peso devem possuir limites estritamente crescentes."
                    )
                limite_anterior = faixa.peso_maximo_kg

        val_min_gratis = _quantizar_moeda(
            _converter_decimal(valor_minimo_frete_gratis, "Valor mínimo para frete grátis")
        )
        adic_padrao = _quantizar_moeda(
            _converter_decimal(adicional_kg_excedente_padrao, "Adicional por kg padrão")
        )
        adic_expressa = _quantizar_moeda(
            _converter_decimal(adicional_kg_excedente_expressa, "Adicional por kg expresso")
        )
        if val_min_gratis < ZERO_MOEDA or adic_padrao < ZERO_MOEDA or adic_expressa < ZERO_MOEDA:
            raise ValidacaoError("Parâmetros monetários do frete não podem ser negativos.")

        self._faixas_peso = faixas
        self._valor_minimo_frete_gratis = val_min_gratis
        self._adicional_padrao = adic_padrao
        self._adicional_expressa = adic_expressa
        self._incluir_limite_minimo = bool(incluir_limite_minimo)

    @property
    def faixas_peso(self) -> tuple[FaixaPeso, ...]:
        return self._faixas_peso

    @property
    def valor_minimo_frete_gratis(self) -> Decimal:
        return self._valor_minimo_frete_gratis

    def calcular(
        self,
        peso_total_kg: Decimal | int | float | str,
        valor_liquido: Decimal | int | float | str,
        modalidade: ModalidadeFrete | str,
        possui_itens: bool = True,
    ) -> tuple[Decimal, bool]:
        """Calcula ``(valor_frete, frete_gratis)`` conforme regras configuradas."""
        peso = _converter_decimal(peso_total_kg, "Peso total")
        liquido = _quantizar_moeda(_converter_decimal(valor_liquido, "Valor líquido"))
        if peso < Decimal("0") or liquido < ZERO_MOEDA:
            raise ValidacaoError("Peso total e valor líquido não podem ser negativos.")

        modalidade_norm = _normalizar_modalidade_frete(modalidade)
        if not possui_itens or peso == Decimal("0"):
            return ZERO_MOEDA, False

        atingiu_minimo = (
            liquido >= self._valor_minimo_frete_gratis
            if self._incluir_limite_minimo
            else liquido > self._valor_minimo_frete_gratis
        )
        if modalidade_norm == ModalidadeFrete.PADRAO and atingiu_minimo:
            return ZERO_MOEDA, True

        for faixa in self._faixas_peso:
            if faixa.peso_maximo_kg is None or peso <= faixa.peso_maximo_kg:
                valor = (
                    faixa.valor_padrao
                    if modalidade_norm == ModalidadeFrete.PADRAO
                    else faixa.valor_expressa
                )
                return _quantizar_moeda(valor), False

        ultima = self._faixas_peso[-1]
        assert ultima.peso_maximo_kg is not None
        excedente = peso - ultima.peso_maximo_kg
        base = (
            ultima.valor_padrao
            if modalidade_norm == ModalidadeFrete.PADRAO
            else ultima.valor_expressa
        )
        adicional = (
            self._adicional_padrao
            if modalidade_norm == ModalidadeFrete.PADRAO
            else self._adicional_expressa
        )
        return _quantizar_moeda(base + excedente * adicional), False


@dataclass(frozen=True)
class ImpostoCategoria:
    """Detalhamento tributário calculado para uma categoria de produto."""

    categoria: CategoriaProduto | str
    aliquota: Decimal
    subtotal_bruto: Decimal
    desconto_aplicado: Decimal
    base_calculo: Decimal
    valor_imposto: Decimal
    isento: bool

    def para_dict(self) -> dict[str, Any]:
        return {
            "categoria": str(self.categoria),
            "aliquota": self.aliquota,
            "subtotal_bruto": self.subtotal_bruto,
            "desconto_aplicado": self.desconto_aplicado,
            "base_calculo": self.base_calculo,
            "valor_imposto": self.valor_imposto,
            "isento": self.isento,
        }


class CalculadoraImpostos:
    """Calcula impostos discriminados por categoria considerando descontos proporcionais."""

    ALIQUOTAS_PADRAO: Mapping[CategoriaProduto | str, Decimal] = MappingProxyType(
        {
            CategoriaProduto.LIVROS: Decimal("0.00"),
            CategoriaProduto.ALIMENTOS: Decimal("0.07"),
            CategoriaProduto.VESTUARIO: Decimal("0.12"),
            CategoriaProduto.ELETRONICOS: Decimal("0.18"),
            CategoriaProduto.OUTROS: Decimal("0.15"),
        }
    )

    def __init__(
        self,
        aliquotas: Mapping[CategoriaProduto | str, Decimal | int | float | str] | None = None,
        aliquota_padrao: Decimal | int | float | str | None = Decimal("0.15"),
    ) -> None:
        mapa: dict[CategoriaProduto | str, Decimal] = dict(self.ALIQUOTAS_PADRAO)
        if aliquotas is not None:
            for cat, taxa in aliquotas.items():
                cat_norm = _normalizar_categoria(cat)
                mapa[cat_norm] = self._validar_aliquota(taxa, f"Alíquota de '{cat_norm}'")

        self._aliquotas = mapa
        self._aliquota_padrao = (
            None
            if aliquota_padrao is None
            else self._validar_aliquota(aliquota_padrao, "Alíquota padrão")
        )

    @staticmethod
    def _validar_aliquota(valor: Decimal | int | float | str, nome: str) -> Decimal:
        taxa = _converter_decimal(valor, nome)
        if taxa < Decimal("0") or taxa > Decimal("1"):
            raise ValidacaoError(
                f"{nome} deve estar em formato decimal entre 0 e 1 (ex.: 0.18 para 18%)."
            )
        return taxa

    @property
    def aliquotas(self) -> Mapping[CategoriaProduto | str, Decimal]:
        return MappingProxyType(self._aliquotas)

    def obter_aliquota(self, categoria: CategoriaProduto | str) -> Decimal:
        cat_norm = _normalizar_categoria(categoria)
        if cat_norm in self._aliquotas:
            return self._aliquotas[cat_norm]
        if self._aliquota_padrao is not None:
            return self._aliquota_padrao
        raise ValidacaoError(f"Não há alíquota configurada para a categoria '{cat_norm}'.")

    def calcular_por_categoria(
        self,
        itens: Sequence[ItemCarrinho],
        descontos_por_item: Mapping[str, Decimal],
    ) -> dict[CategoriaProduto | str, ImpostoCategoria]:
        """Calcula impostos por categoria abatendo os descontos aplicados aos respectivos itens."""
        totais_brutos: dict[CategoriaProduto | str, Decimal] = {}
        totais_descontos: dict[CategoriaProduto | str, Decimal] = {}

        for item in itens:
            cat = item.produto.categoria
            totais_brutos[cat] = totais_brutos.get(cat, ZERO_MOEDA) + item.subtotal_bruto
            desconto_item = descontos_por_item.get(item.produto.id, ZERO_MOEDA)
            totais_descontos[cat] = totais_descontos.get(cat, ZERO_MOEDA) + desconto_item

        resultado: dict[CategoriaProduto | str, ImpostoCategoria] = {}
        for cat, bruto in totais_brutos.items():
            bruto_q = _quantizar_moeda(bruto)
            desconto_q = min(_quantizar_moeda(totais_descontos[cat]), bruto_q)
            base_calculo = max(ZERO_MOEDA, _quantizar_moeda(bruto_q - desconto_q))
            aliquota = self.obter_aliquota(cat)
            valor_imposto = _quantizar_moeda(base_calculo * aliquota)
            resultado[cat] = ImpostoCategoria(
                categoria=cat,
                aliquota=aliquota,
                subtotal_bruto=bruto_q,
                desconto_aplicado=desconto_q,
                base_calculo=base_calculo,
                valor_imposto=valor_imposto,
                isento=aliquota == Decimal("0"),
            )
        return resultado


@dataclass(frozen=True)
class ResumoItem:
    """Representação estruturada de um item no resumo da compra."""

    produto_id: str
    nome: str
    categoria: CategoriaProduto | str
    quantidade: int
    preco_unitario: Decimal
    peso_unitario_kg: Decimal
    peso_total_kg: Decimal
    subtotal_bruto: Decimal
    desconto_proporcional: Decimal
    subtotal_liquido: Decimal

    def para_dict(self) -> dict[str, Any]:
        return {
            "produto_id": self.produto_id,
            "nome": self.nome,
            "categoria": str(self.categoria),
            "quantidade": self.quantidade,
            "preco_unitario": self.preco_unitario,
            "peso_unitario_kg": self.peso_unitario_kg,
            "peso_total_kg": self.peso_total_kg,
            "subtotal_bruto": self.subtotal_bruto,
            "desconto_proporcional": self.desconto_proporcional,
            "subtotal_liquido": self.subtotal_liquido,
        }


@dataclass(frozen=True)
class DescontoAplicado:
    """Detalhamento individual de um cupom aplicado no carrinho."""

    codigo: str
    tipo: TipoDesconto
    valor_configurado: Decimal
    exclusivo: bool
    categoria_elegivel: CategoriaProduto | str | None
    valor_minimo: Decimal | None
    valor_descontado: Decimal
    elegivel: bool

    def para_dict(self) -> dict[str, Any]:
        return {
            "codigo": self.codigo,
            "tipo": str(self.tipo),
            "valor_configurado": self.valor_configurado,
            "exclusivo": self.exclusivo,
            "categoria_elegivel": (
                None if self.categoria_elegivel is None else str(self.categoria_elegivel)
            ),
            "valor_minimo": self.valor_minimo,
            "valor_descontado": self.valor_descontado,
            "elegivel": self.elegivel,
        }


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo estruturado completo da compra realizada no carrinho."""

    itens: tuple[ResumoItem, ...]
    quantidade_total_itens: int
    peso_total_kg: Decimal
    subtotal_bruto: Decimal
    descontos_discriminados: tuple[DescontoAplicado, ...]
    desconto_total: Decimal
    subtotal_liquido: Decimal
    impostos_por_categoria: Mapping[CategoriaProduto | str, ImpostoCategoria]
    imposto_total: Decimal
    modalidade_frete: ModalidadeFrete
    valor_frete: Decimal
    frete_gratis: bool
    total_final: Decimal

    def para_dict(self) -> dict[str, Any]:
        return {
            "itens": [item.para_dict() for item in self.itens],
            "quantidade_total_itens": self.quantidade_total_itens,
            "peso_total_kg": self.peso_total_kg,
            "subtotal_bruto": self.subtotal_bruto,
            "descontos_discriminados": [d.para_dict() for d in self.descontos_discriminados],
            "desconto_total": self.desconto_total,
            "subtotal_liquido": self.subtotal_liquido,
            "impostos_por_categoria": {
                str(cat): imp.para_dict() for cat, imp in self.impostos_por_categoria.items()
            },
            "imposto_total": self.imposto_total,
            "modalidade_frete": str(self.modalidade_frete),
            "valor_frete": self.valor_frete,
            "frete_gratis": self.frete_gratis,
            "total_final": self.total_final,
        }


class CarrinhoCompras:
    """Gerencia itens, cupons, cálculo de frete, impostos e resumo final da compra."""

    def __init__(
        self,
        calculadora_frete: CalculadoraFrete | None = None,
        calculadora_impostos: CalculadoraImpostos | None = None,
        modalidade_frete: ModalidadeFrete | str = ModalidadeFrete.PADRAO,
        impostos_inclusos_no_preco: bool = False,
    ) -> None:
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: dict[str, Cupom] = {}
        self._calculadora_frete = (
            CalculadoraFrete() if calculadora_frete is None else calculadora_frete
        )
        self._calculadora_impostos = (
            CalculadoraImpostos() if calculadora_impostos is None else calculadora_impostos
        )
        self._modalidade_frete = _normalizar_modalidade_frete(modalidade_frete)
        self._impostos_inclusos_no_preco = bool(impostos_inclusos_no_preco)

    @staticmethod
    def _extrair_produto_id(produto_ou_id: Produto | str) -> str:
        if isinstance(produto_ou_id, Produto):
            return produto_ou_id.id
        return _normalizar_texto_obrigatorio(produto_ou_id, "Identificador do produto")

    @property
    def itens(self) -> tuple[ItemCarrinho, ...]:
        return tuple(self._itens.values())

    @property
    def cupons(self) -> tuple[Cupom, ...]:
        return tuple(self._cupons.values())

    @property
    def modalidade_frete(self) -> ModalidadeFrete:
        return self._modalidade_frete

    @modalidade_frete.setter
    def modalidade_frete(self, modalidade: ModalidadeFrete | str) -> None:
        self.definir_modalidade_frete(modalidade)

    def definir_modalidade_frete(self, modalidade: ModalidadeFrete | str) -> None:
        self._modalidade_frete = _normalizar_modalidade_frete(modalidade)

    @property
    def esta_vazio(self) -> bool:
        return len(self._itens) == 0

    @property
    def quantidade_total_itens(self) -> int:
        return sum(item.quantidade for item in self._itens.values())

    @property
    def peso_total_kg(self) -> Decimal:
        return sum((item.peso_total_kg for item in self._itens.values()), Decimal("0"))

    @property
    def subtotal_bruto(self) -> Decimal:
        return self.calcular_subtotal_bruto()

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        """Adiciona um produto ao carrinho ou incrementa sua quantidade se já existente."""
        if not isinstance(produto, Produto):
            raise ValidacaoError("É necessário informar uma instância válida de Produto.")
        qtd = _validar_inteiro_positivo(quantidade, "Quantidade")

        if produto.id in self._itens:
            item_atual = self._itens[produto.id]
            if item_atual.produto != produto:
                raise ValidacaoError(
                    f"Já existe um produto com identificador '{produto.id}' "
                    "e atributos diferentes no carrinho."
                )
            novo_item = ItemCarrinho(produto=produto, quantidade=item_atual.quantidade + qtd)
        else:
            novo_item = ItemCarrinho(produto=produto, quantidade=qtd)

        self._itens[produto.id] = novo_item
        return novo_item

    def atualizar_quantidade(self, produto_ou_id: Produto | str, quantidade: int) -> ItemCarrinho:
        """Atualiza a quantidade de um item já presente no carrinho."""
        produto_id = self._extrair_produto_id(produto_ou_id)
        if produto_id not in self._itens:
            raise ItemNaoEncontradoError(f"Produto '{produto_id}' não encontrado no carrinho.")
        qtd = _validar_inteiro_positivo(quantidade, "Quantidade")
        item_atualizado = ItemCarrinho(produto=self._itens[produto_id].produto, quantidade=qtd)
        self._itens[produto_id] = item_atualizado
        return item_atualizado

    def remover_item(self, produto_ou_id: Produto | str) -> ItemCarrinho:
        """Remove um item do carrinho pelo produto ou seu identificador."""
        produto_id = self._extrair_produto_id(produto_ou_id)
        if produto_id not in self._itens:
            raise ItemNaoEncontradoError(f"Produto '{produto_id}' não encontrado no carrinho.")
        return self._itens.pop(produto_id)

    def obter_item(self, produto_ou_id: Produto | str) -> ItemCarrinho | None:
        """Retorna o item do carrinho correspondente ao produto, se existir."""
        produto_id = self._extrair_produto_id(produto_ou_id)
        return self._itens.get(produto_id)

    def limpar_itens(self) -> None:
        """Remove todos os itens do carrinho."""
        self._itens.clear()

    def calcular_subtotal_bruto(self) -> Decimal:
        """Calcula o subtotal bruto de todos os itens presentes no carrinho."""
        total = sum((item.subtotal_bruto for item in self._itens.values()), ZERO_MOEDA)
        return _quantizar_moeda(total)

    def _calcular_subtotal_categoria(self, categoria: CategoriaProduto | str) -> Decimal:
        cat_norm = _normalizar_categoria(categoria)
        total = sum(
            (
                item.subtotal_bruto
                for item in self._itens.values()
                if item.produto.categoria == cat_norm
            ),
            ZERO_MOEDA,
        )
        return _quantizar_moeda(total)

    def aplicar_cupom(self, cupom: Cupom) -> None:
        """Valida regras de duplicidade, exclusividade e elegibilidade e aplica o cupom."""
        if not isinstance(cupom, Cupom):
            raise ValidacaoError("É necessário informar uma instância válida de Cupom.")

        if cupom.codigo in self._cupons:
            raise CupomDuplicadoError(f"O cupom '{cupom.codigo}' já foi aplicado ao carrinho.")

        for existente in self._cupons.values():
            if existente.exclusivo:
                raise ConflitoCupomError(
                    f"Não é possível aplicar '{cupom.codigo}': o cupom exclusivo "
                    f"'{existente.codigo}' já está ativo no carrinho."
                )

        if cupom.exclusivo and self._cupons:
            codigos_ativos = ", ".join(self._cupons.keys())
            raise ConflitoCupomError(
                f"O cupom exclusivo '{cupom.codigo}' não pode ser combinado com os "
                f"cupons já aplicados ({codigos_ativos})."
            )

        if cupom.valor_minimo is not None and self.subtotal_bruto < cupom.valor_minimo:
            raise CupomNaoAplicavelError(
                f"Subtotal bruto ({self.subtotal_bruto:.2f}) é inferior ao mínimo "
                f"exigido pelo cupom '{cupom.codigo}' ({cupom.valor_minimo:.2f})."
            )

        if cupom.categoria_elegivel is not None:
            subtotal_cat = self._calcular_subtotal_categoria(cupom.categoria_elegivel)
            if subtotal_cat <= ZERO_MOEDA:
                raise CupomNaoAplicavelError(
                    f"O carrinho não possui itens elegíveis da categoria "
                    f"'{cupom.categoria_elegivel}' para o cupom '{cupom.codigo}'."
                )

        self._cupons[cupom.codigo] = cupom

    def remover_cupom(self, codigo: str) -> Cupom:
        """Remove um cupom previamente aplicado ao carrinho."""
        codigo_norm = _normalizar_texto_obrigatorio(codigo, "Código do cupom").upper()
        if codigo_norm not in self._cupons:
            raise CupomNaoEncontradoError(
                f"Cupom '{codigo_norm}' não está aplicado ao carrinho."
            )
        return self._cupons.pop(codigo_norm)

    def limpar_cupons(self) -> None:
        """Remove todos os cupons aplicados ao carrinho."""
        self._cupons.clear()

    def _calcular_alocacao_descontos(
        self,
    ) -> tuple[tuple[DescontoAplicado, ...], dict[str, Decimal], Decimal]:
        itens = list(self._itens.values())
        subtotal_bruto = self.calcular_subtotal_bruto()

        if not itens or subtotal_bruto <= ZERO_MOEDA:
            discriminados = tuple(
                DescontoAplicado(
                    codigo=c.codigo,
                    tipo=c.tipo,
                    valor_configurado=c.valor,
                    exclusivo=c.exclusivo,
                    categoria_elegivel=c.categoria_elegivel,
                    valor_minimo=c.valor_minimo,
                    valor_descontado=ZERO_MOEDA,
                    elegivel=False,
                )
                for c in self._cupons.values()
            )
            return discriminados, {item.produto.id: ZERO_MOEDA for item in itens}, ZERO_MOEDA

        limites_centavos = [_para_centavos(item.subtotal_bruto) for item in itens]
        descontos_item_centavos = [0] * len(itens)

        # Cupons restritos a categoria são processados antes de cupons gerais
        # para evitar desperdício do teto específico da categoria.
        cupons_ordenados = sorted(
            self._cupons.values(),
            key=lambda c: 0 if c.categoria_elegivel is not None else 1,
        )
        resultados_por_codigo: dict[str, tuple[Decimal, bool]] = {}

        for cupom in cupons_ordenados:
            if cupom.valor_minimo is not None and subtotal_bruto < cupom.valor_minimo:
                resultados_por_codigo[cupom.codigo] = (ZERO_MOEDA, False)
                continue

            if cupom.categoria_elegivel is None:
                indices_elegiveis = list(range(len(itens)))
            else:
                indices_elegiveis = [
                    idx
                    for idx, item in enumerate(itens)
                    if item.produto.categoria == cupom.categoria_elegivel
                ]

            if not indices_elegiveis:
                resultados_por_codigo[cupom.codigo] = (ZERO_MOEDA, False)
                continue

            base_bruta_elegivel = sum(
                (itens[idx].subtotal_bruto for idx in indices_elegiveis),
                ZERO_MOEDA,
            )
            if base_bruta_elegivel <= ZERO_MOEDA:
                resultados_por_codigo[cupom.codigo] = (ZERO_MOEDA, False)
                continue

            capacidade_disponivel = sum(limites_centavos[idx] for idx in indices_elegiveis)
            if capacidade_disponivel <= 0:
                resultados_por_codigo[cupom.codigo] = (ZERO_MOEDA, True)
                continue

            if cupom.tipo == TipoDesconto.PERCENTUAL:
                nominal_centavos = _para_centavos(
                    _quantizar_moeda(base_bruta_elegivel * cupom.valor / Decimal("100"))
                )
            else:
                nominal_centavos = _para_centavos(_quantizar_moeda(cupom.valor))

            alvo_centavos = min(nominal_centavos, capacidade_disponivel)
            pesos_elegiveis = [_para_centavos(itens[idx].subtotal_bruto) for idx in indices_elegiveis]
            limites_elegiveis = [limites_centavos[idx] for idx in indices_elegiveis]

            alocados = _distribuir_centavos_com_limite(
                alvo_centavos,
                pesos_elegiveis,
                limites_elegiveis,
            )

            total_cupom_centavos = 0
            for pos, idx_item in enumerate(indices_elegiveis):
                valor_alocado = alocados[pos]
                limites_centavos[idx_item] -= valor_alocado
                descontos_item_centavos[idx_item] += valor_alocado
                total_cupom_centavos += valor_alocado

            resultados_por_codigo[cupom.codigo] = (_de_centavos(total_cupom_centavos), True)

        discriminados = tuple(
            DescontoAplicado(
                codigo=c.codigo,
                tipo=c.tipo,
                valor_configurado=c.valor,
                exclusivo=c.exclusivo,
                categoria_elegivel=c.categoria_elegivel,
                valor_minimo=c.valor_minimo,
                valor_descontado=resultados_por_codigo[c.codigo][0],
                elegivel=resultados_por_codigo[c.codigo][1],
            )
            for c in self._cupons.values()
        )
        descontos_por_item = {
            itens[idx].produto.id: _de_centavos(descontos_item_centavos[idx])
            for idx in range(len(itens))
        }
        desconto_total = _de_centavos(sum(descontos_item_centavos))
        return discriminados, descontos_por_item, desconto_total

    def calcular_desconto_total(self) -> Decimal:
        """Retorna o desconto total efetivo aplicado aos itens do carrinho."""
        _, _, desconto_total = self._calcular_alocacao_descontos()
        return desconto_total

    def calcular_subtotal_liquido(self) -> Decimal:
        """Retorna o valor líquido dos itens após todos os descontos aplicados."""
        subtotal = self.calcular_subtotal_bruto()
        desconto = self.calcular_desconto_total()
        return max(ZERO_MOEDA, _quantizar_moeda(subtotal - desconto))

    def calcular_frete(self, modalidade: ModalidadeFrete | str | None = None) -> Decimal:
        """Calcula o frete considerando peso total, modalidade e valor líquido após descontos."""
        mod = self._modalidade_frete if modalidade is None else _normalizar_modalidade_frete(modalidade)
        valor_frete, _ = self._calculadora_frete.calcular(
            peso_total_kg=self.peso_total_kg,
            valor_liquido=self.calcular_subtotal_liquido(),
            modalidade=mod,
            possui_itens=not self.esta_vazio,
        )
        return valor_frete

    def calcular_impostos(self) -> dict[CategoriaProduto | str, ImpostoCategoria]:
        """Calcula os impostos discriminados por categoria considerando os descontos."""
        _, descontos_por_item, _ = self._calcular_alocacao_descontos()
        return self._calculadora_impostos.calcular_por_categoria(
            self.itens,
            descontos_por_item,
        )

    def calcular_imposto_total(self) -> Decimal:
        """Retorna o somatório dos impostos de todas as categorias presentes no carrinho."""
        impostos = self.calcular_impostos()
        return _quantizar_moeda(sum((imp.valor_imposto for imp in impostos.values()), ZERO_MOEDA))

    def calcular_total_final(self, modalidade: ModalidadeFrete | str | None = None) -> Decimal:
        """Retorna o valor final da compra considerando descontos, impostos e frete."""
        return self.gerar_resumo(modalidade=modalidade).total_final

    def gerar_resumo(self, modalidade: ModalidadeFrete | str | None = None) -> ResumoCompra:
        """Gera um resumo estruturado completo da compra."""
        modalidade_efetiva = (
            self._modalidade_frete
            if modalidade is None
            else _normalizar_modalidade_frete(modalidade)
        )
        itens_atuais = self.itens
        subtotal_bruto = self.calcular_subtotal_bruto()
        descontos_discriminados, descontos_por_item, desconto_total = (
            self._calcular_alocacao_descontos()
        )
        subtotal_liquido = max(ZERO_MOEDA, _quantizar_moeda(subtotal_bruto - desconto_total))

        resumo_itens = tuple(
            ResumoItem(
                produto_id=item.produto.id,
                nome=item.produto.nome,
                categoria=item.produto.categoria,
                quantidade=item.quantidade,
                preco_unitario=item.produto.preco_unitario,
                peso_unitario_kg=item.produto.peso_kg,
                peso_total_kg=item.peso_total_kg,
                subtotal_bruto=item.subtotal_bruto,
                desconto_proporcional=descontos_por_item[item.produto.id],
                subtotal_liquido=_quantizar_moeda(
                    item.subtotal_bruto - descontos_por_item[item.produto.id]
                ),
            )
            for item in itens_atuais
        )

        impostos_cat = self._calculadora_impostos.calcular_por_categoria(
            itens_atuais,
            descontos_por_item,
        )
        imposto_total = _quantizar_moeda(
            sum((imp.valor_imposto for imp in impostos_cat.values()), ZERO_MOEDA)
        )

        peso_total = self.peso_total_kg
        valor_frete, frete_gratis = self._calculadora_frete.calcular(
            peso_total_kg=peso_total,
            valor_liquido=subtotal_liquido,
            modalidade=modalidade_efetiva,
            possui_itens=bool(itens_atuais),
        )

        base_total = (
            subtotal_liquido
            if self._impostos_inclusos_no_preco
            else subtotal_liquido + imposto_total
        )
        total_final = _quantizar_moeda(base_total + valor_frete)

        return ResumoCompra(
            itens=resumo_itens,
            quantidade_total_itens=self.quantidade_total_itens,
            peso_total_kg=peso_total,
            subtotal_bruto=subtotal_bruto,
            descontos_discriminados=descontos_discriminados,
            desconto_total=desconto_total,
            subtotal_liquido=subtotal_liquido,
            impostos_por_categoria=MappingProxyType(impostos_cat),
            imposto_total=imposto_total,
            modalidade_frete=modalidade_efetiva,
            valor_frete=valor_frete,
            frete_gratis=frete_gratis,
            total_final=total_final,
        )


if __name__ == "__main__":
    carrinho = CarrinhoCompras()

    livro = Produto("LIV-01", "Arquitetura Limpa", Decimal("100.00"), CategoriaProduto.LIVROS, Decimal("0.50"))
    fone = Produto("ELE-01", "Fone Bluetooth", Decimal("150.00"), CategoriaProduto.ELETRONICOS, Decimal("0.30"))
    cafe = Produto("ALI-01", "Café Especial 500g", Decimal("50.00"), CategoriaProduto.ALIMENTOS, Decimal("0.50"))

    carrinho.adicionar_item(livro, 1)
    carrinho.adicionar_item(fone, 2)
    carrinho.adicionar_item(cafe, 2)

    cupom_eletronicos = Cupom(
        codigo="ELET10",
        tipo=TipoDesconto.PERCENTUAL,
        valor=Decimal("10"),
        exclusivo=False,
        categoria_elegivel=CategoriaProduto.ELETRONICOS,
    )
    cupom_geral = Cupom(
        codigo="BEMVINDO50",
        tipo=TipoDesconto.VALOR_FIXO,
        valor=Decimal("50.00"),
        exclusivo=False,
        valor_minimo=Decimal("200.00"),
    )

    carrinho.aplicar_cupom(cupom_eletronicos)
    carrinho.aplicar_cupom(cupom_geral)

    resumo_padrao = carrinho.gerar_resumo(ModalidadeFrete.PADRAO)
    resumo_expresso = carrinho.gerar_resumo(ModalidadeFrete.EXPRESSA)

    print("Subtotal bruto:", resumo_padrao.subtotal_bruto)
    print("Desconto total:", resumo_padrao.desconto_total)
    print("Subtotal líquido:", resumo_padrao.subtotal_liquido)
    print("Impostos por categoria:", {str(k): v.valor_imposto for k, v in resumo_padrao.impostos_por_categoria.items()})
    print("Frete padrão (grátis):", resumo_padrao.valor_frete, resumo_padrao.frete_gratis)
    print("Total final (padrão):", resumo_padrao.total_final)
    print("Frete expresso:", resumo_expresso.valor_frete)
    print("Total final (expresso):", resumo_expresso.total_final)
