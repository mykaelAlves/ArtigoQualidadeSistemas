from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_FLOOR, ROUND_HALF_UP
from enum import Enum
import math
from types import MappingProxyType
from typing import Mapping, Optional, Sequence, Union


NumeroDecimal = Union[Decimal, int, str, float]
CENTAVO = Decimal("0.01")


# =============================================================================
# Exceções de Domínio
# =============================================================================


class CarrinhoError(Exception):
    """Exceção base para erros no sistema de carrinho de compras."""


class ValidacaoError(CarrinhoError, ValueError):
    """Erro lançado quando argumentos de entrada violam restrições do domínio."""


class ItemNaoEncontradoError(CarrinhoError, KeyError):
    """Erro lançado quando o produto consultado não existe no carrinho."""


class ProdutoConflitanteError(CarrinhoError):
    """Erro lançado ao adicionar produto distinto com ID já presente no carrinho."""


class CupomError(CarrinhoError):
    """Exceção base para falhas relacionadas à aplicação ou gestão de cupons."""


class CupomDuplicadoError(CupomError):
    """Erro lançado ao tentar aplicar um código de cupom já ativo no carrinho."""


class ConflitoCupomError(CupomError):
    """Erro lançado ao tentar combinar um cupom exclusivo com outros cupons."""


class CupomInaplicavelError(CupomError):
    """Erro lançado quando o carrinho não atende às regras de elegibilidade do cupom."""


# =============================================================================
# Enumerações
# =============================================================================


class CategoriaProduto(Enum):
    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(Enum):
    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class ModalidadeFrete(Enum):
    PADRAO = "padrao"
    EXPRESSA = "expressa"


# =============================================================================
# Utilitários de Validação e Precisão Monetária
# =============================================================================


def _para_decimal(valor: NumeroDecimal, campo: str) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoError(f"O campo '{campo}' não aceita valores booleanos.")
    if isinstance(valor, float):
        if not math.isfinite(valor):
            raise ValidacaoError(f"O campo '{campo}' deve ser um número finito.")
        return Decimal(str(valor))
    if isinstance(valor, (int, Decimal)):
        resultado = Decimal(valor)
    elif isinstance(valor, str):
        texto = valor.strip()
        if not texto:
            raise ValidacaoError(f"O campo '{campo}' não pode ser vazio.")
        try:
            resultado = Decimal(texto)
        except InvalidOperation as exc:
            raise ValidacaoError(f"Valor inválido para '{campo}': {valor!r}.") from exc
    else:
        raise ValidacaoError(
            f"Tipo inválido para '{campo}': esperado numérico, recebido {type(valor).__name__}."
        )
    if not resultado.is_finite():
        raise ValidacaoError(f"O campo '{campo}' deve ser um número finito.")
    return resultado


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _validar_inteiro_positivo(valor: int, campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ValidacaoError(f"O campo '{campo}' deve ser um inteiro positivo.")
    return valor


def _validar_texto_nao_vazio(valor: str, campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"O campo '{campo}' deve ser uma string não vazia.")
    return valor.strip()


def _normalizar_categoria(categoria: Union[CategoriaProduto, str]) -> CategoriaProduto:
    if isinstance(categoria, CategoriaProduto):
        return categoria
    if isinstance(categoria, str):
        try:
            return CategoriaProduto(categoria.strip().lower())
        except ValueError as exc:
            raise ValidacaoError(f"Categoria inválida: {categoria!r}.") from exc
    raise ValidacaoError(f"Tipo inválido para categoria: {type(categoria).__name__}.")


def _normalizar_tipo_desconto(tipo: Union[TipoDesconto, str]) -> TipoDesconto:
    if isinstance(tipo, TipoDesconto):
        return tipo
    if isinstance(tipo, str):
        try:
            return TipoDesconto(tipo.strip().lower())
        except ValueError as exc:
            raise ValidacaoError(f"Tipo de desconto inválido: {tipo!r}.") from exc
    raise ValidacaoError(f"Tipo inválido para tipo de desconto: {type(tipo).__name__}.")


def _normalizar_modalidade_frete(
    modalidade: Union[ModalidadeFrete, str],
) -> ModalidadeFrete:
    if isinstance(modalidade, ModalidadeFrete):
        return modalidade
    if isinstance(modalidade, str):
        try:
            return ModalidadeFrete(modalidade.strip().lower())
        except ValueError as exc:
            raise ValidacaoError(f"Modalidade de frete inválida: {modalidade!r}.") from exc
    raise ValidacaoError(
        f"Tipo inválido para modalidade de frete: {type(modalidade).__name__}."
    )


def _distribuir_proporcionalmente(
    total: Decimal,
    chaves: Sequence[str],
    pesos: Mapping[str, Decimal],
    limites: Mapping[str, Decimal],
) -> dict[str, Decimal]:
    """Distribui um valor monetário entre chaves proporcionalmente aos pesos, em centavos exatos."""
    total_arredondado = _arredondar_moeda(total)
    total_centavos = int(
        (total_arredondado * 100).to_integral_value(rounding=ROUND_HALF_UP)
    )
    resultado_centavos: dict[str, int] = {chave: 0 for chave in chaves}
    if total_centavos <= 0 or not chaves:
        return {chave: Decimal("0.00") for chave in chaves}

    soma_pesos = sum((pesos[chave] for chave in chaves), Decimal("0"))
    if soma_pesos <= 0:
        return {chave: Decimal("0.00") for chave in chaves}

    limites_centavos = {
        chave: int(
            (_arredondar_moeda(limites[chave]) * 100).to_integral_value(
                rounding=ROUND_HALF_UP
            )
        )
        for chave in chaves
    }

    restos: list[tuple[Decimal, int, str]] = []
    alocados = 0

    for indice, chave in enumerate(chaves):
        cota_exata = (Decimal(total_centavos) * pesos[chave]) / soma_pesos
        piso = int(cota_exata.to_integral_value(rounding=ROUND_FLOOR))
        atribuido = min(piso, limites_centavos[chave])
        resultado_centavos[chave] = atribuido
        alocados += atribuido
        if atribuido < limites_centavos[chave]:
            restos.append((cota_exata - Decimal(atribuido), -indice, chave))

    restante = total_centavos - alocados
    restos.sort(reverse=True)

    while restante > 0 and restos:
        progresso = False
        novos_restos: list[tuple[Decimal, int, str]] = []
        for resto, neg_indice, chave in restos:
            if restante > 0 and resultado_centavos[chave] < limites_centavos[chave]:
                resultado_centavos[chave] += 1
                restante -= 1
                progresso = True
            if resultado_centavos[chave] < limites_centavos[chave]:
                novos_restos.append((resto, neg_indice, chave))
        if not progresso:
            break
        restos = novos_restos

    return {
        chave: (Decimal(centavos) / Decimal("100")).quantize(CENTAVO)
        for chave, centavos in resultado_centavos.items()
    }


# =============================================================================
# Entidades e Regras de Negócio
# =============================================================================


@dataclass(frozen=True)
class Produto:
    id: str
    nome: str
    preco_unitario: Decimal
    categoria: CategoriaProduto
    peso_kg: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _validar_texto_nao_vazio(self.id, "id"))
        object.__setattr__(self, "nome", _validar_texto_nao_vazio(self.nome, "nome"))

        preco = _para_decimal(self.preco_unitario, "preco_unitario")
        if preco < 0:
            raise ValidacaoError("O preço unitário não pode ser negativo.")
        object.__setattr__(self, "preco_unitario", preco)

        object.__setattr__(
            self, "categoria", _normalizar_categoria(self.categoria)
        )

        peso = _para_decimal(self.peso_kg, "peso_kg")
        if peso < 0:
            raise ValidacaoError("O peso do produto não pode ser negativo.")
        object.__setattr__(self, "peso_kg", peso)


@dataclass(frozen=True)
class ItemCarrinho:
    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValidacaoError("O item deve referenciar uma instância válida de Produto.")
        object.__setattr__(
            self,
            "quantidade",
            _validar_inteiro_positivo(self.quantidade, "quantidade"),
        )

    @property
    def subtotal(self) -> Decimal:
        return _arredondar_moeda(self.produto.preco_unitario * self.quantidade)

    @property
    def peso_total_kg(self) -> Decimal:
        return self.produto.peso_kg * self.quantidade


@dataclass(frozen=True)
class Cupom:
    codigo: str
    tipo: TipoDesconto
    valor: Decimal
    exclusivo: bool = False
    valor_minimo_compra: Optional[Decimal] = None
    categoria_elegivel: Optional[CategoriaProduto] = None

    def __post_init__(self) -> None:
        codigo_norm = _validar_texto_nao_vazio(self.codigo, "codigo").upper()
        object.__setattr__(self, "codigo", codigo_norm)

        tipo_norm = _normalizar_tipo_desconto(self.tipo)
        object.__setattr__(self, "tipo", tipo_norm)

        valor_dec = _para_decimal(self.valor, "valor")
        if valor_dec <= 0:
            raise ValidacaoError("O valor do cupom deve ser maior que zero.")
        if tipo_norm == TipoDesconto.PERCENTUAL and valor_dec > Decimal("100"):
            raise ValidacaoError("Cupons percentuais não podem exceder 100%.")
        object.__setattr__(self, "valor", valor_dec)

        if not isinstance(self.exclusivo, bool):
            raise ValidacaoError("O campo 'exclusivo' deve ser um booleano.")

        if self.valor_minimo_compra is not None:
            minimo = _para_decimal(self.valor_minimo_compra, "valor_minimo_compra")
            if minimo < 0:
                raise ValidacaoError("O valor mínimo de compra não pode ser negativo.")
            object.__setattr__(self, "valor_minimo_compra", _arredondar_moeda(minimo))

        if self.categoria_elegivel is not None:
            object.__setattr__(
                self,
                "categoria_elegivel",
                _normalizar_categoria(self.categoria_elegivel),
            )


@dataclass(frozen=True)
class FaixaPesoFrete:
    peso_maximo_kg: Optional[Decimal]
    valor_padrao: Decimal
    valor_expresso: Decimal
    adicional_por_kg_excedente_padrao: Decimal = Decimal("0.00")
    adicional_por_kg_excedente_expresso: Decimal = Decimal("0.00")

    def __post_init__(self) -> None:
        if self.peso_maximo_kg is not None:
            peso_max = _para_decimal(self.peso_maximo_kg, "peso_maximo_kg")
            if peso_max <= 0:
                raise ValidacaoError("O peso máximo da faixa deve ser maior que zero.")
            object.__setattr__(self, "peso_maximo_kg", peso_max)

        for campo in (
            "valor_padrao",
            "valor_expresso",
            "adicional_por_kg_excedente_padrao",
            "adicional_por_kg_excedente_expresso",
        ):
            val = _para_decimal(getattr(self, campo), campo)
            if val < 0:
                raise ValidacaoError(f"O campo '{campo}' não pode ser negativo.")
            object.__setattr__(self, campo, _arredondar_moeda(val))


def _faixas_frete_padrao() -> tuple[FaixaPesoFrete, ...]:
    return (
        FaixaPesoFrete(Decimal("1.0"), Decimal("15.00"), Decimal("30.00")),
        FaixaPesoFrete(Decimal("5.0"), Decimal("25.00"), Decimal("45.00")),
        FaixaPesoFrete(Decimal("10.0"), Decimal("40.00"), Decimal("70.00")),
        FaixaPesoFrete(
            None,
            Decimal("40.00"),
            Decimal("70.00"),
            Decimal("5.00"),
            Decimal("8.00"),
        ),
    )


@dataclass(frozen=True)
class PoliticaFrete:
    valor_minimo_frete_gratis: Decimal = Decimal("200.00")
    faixas: Sequence[FaixaPesoFrete] = _faixas_frete_padrao()
    frete_gratis_peso_zero: bool = True

    def __post_init__(self) -> None:
        minimo = _para_decimal(
            self.valor_minimo_frete_gratis, "valor_minimo_frete_gratis"
        )
        if minimo < 0:
            raise ValidacaoError(
                "O valor mínimo para frete grátis não pode ser negativo."
            )
        object.__setattr__(self, "valor_minimo_frete_gratis", _arredondar_moeda(minimo))

        if not isinstance(self.frete_gratis_peso_zero, bool):
            raise ValidacaoError("O campo 'frete_gratis_peso_zero' deve ser booleano.")

        faixas_tupla = tuple(self.faixas)
        if not faixas_tupla:
            raise ValidacaoError("A política de frete deve definir ao menos uma faixa.")

        peso_anterior = Decimal("0")
        for indice, faixa in enumerate(faixas_tupla):
            if not isinstance(faixa, FaixaPesoFrete):
                raise ValidacaoError("Todas as faixas devem ser instâncias de FaixaPesoFrete.")
            eh_ultima = indice == len(faixas_tupla) - 1
            if faixa.peso_maximo_kg is None:
                if not eh_ultima:
                    raise ValidacaoError(
                        "Apenas a última faixa de peso pode ter limite superior aberto (None)."
                    )
            else:
                if faixa.peso_maximo_kg <= peso_anterior:
                    raise ValidacaoError(
                        "As faixas de peso devem estar em ordem estritamente crescente."
                    )
                peso_anterior = faixa.peso_maximo_kg

        if faixas_tupla[-1].peso_maximo_kg is not None:
            raise ValidacaoError(
                "A última faixa de peso deve possuir peso_maximo_kg=None para cobrir qualquer excesso."
            )

        object.__setattr__(self, "faixas", faixas_tupla)

    def calcular_frete(
        self,
        peso_total_kg: Decimal,
        valor_liquido: Decimal,
        modalidade: ModalidadeFrete,
        *,
        carrinho_vazio: bool = False,
    ) -> tuple[Decimal, bool]:
        peso = _para_decimal(peso_total_kg, "peso_total_kg")
        liquido = _para_decimal(valor_liquido, "valor_liquido")
        modalidade_norm = _normalizar_modalidade_frete(modalidade)

        if peso < 0 or liquido < 0:
            raise ValidacaoError("Peso total e valor líquido devem ser não negativos.")

        if carrinho_vazio:
            return Decimal("0.00"), False

        if peso == Decimal("0") and self.frete_gratis_peso_zero:
            return Decimal("0.00"), True

        if (
            modalidade_norm == ModalidadeFrete.PADRAO
            and liquido >= self.valor_minimo_frete_gratis
        ):
            return Decimal("0.00"), True

        limite_anterior = Decimal("0")
        for faixa in self.faixas:
            if faixa.peso_maximo_kg is None or peso <= faixa.peso_maximo_kg:
                if modalidade_norm == ModalidadeFrete.PADRAO:
                    base = faixa.valor_padrao
                    adicional = faixa.adicional_por_kg_excedente_padrao
                else:
                    base = faixa.valor_expresso
                    adicional = faixa.adicional_por_kg_excedente_expresso

                if faixa.peso_maximo_kg is None and peso > limite_anterior and adicional > 0:
                    excedente = peso - limite_anterior
                    valor = base + (excedente * adicional)
                else:
                    valor = base

                return _arredondar_moeda(valor), False

            limite_anterior = faixa.peso_maximo_kg

        raise ValidacaoError("Nenhuma faixa de peso aplicável foi encontrada.")


def _aliquotas_padrao() -> dict[CategoriaProduto, Decimal]:
    return {
        CategoriaProduto.ALIMENTOS: Decimal("0.07"),
        CategoriaProduto.VESTUARIO: Decimal("0.12"),
        CategoriaProduto.ELETRONICOS: Decimal("0.18"),
        CategoriaProduto.LIVROS: Decimal("0.00"),
    }


class PoliticaImpostos:
    """Define alíquotas tributárias por categoria de produto, garantindo isenção para livros."""

    def __init__(
        self,
        aliquotas: Optional[Mapping[CategoriaProduto, NumeroDecimal]] = None,
    ) -> None:
        config = _aliquotas_padrao()
        if aliquotas is not None:
            for categoria, aliquota in aliquotas.items():
                cat_norm = _normalizar_categoria(categoria)
                aliq_dec = _para_decimal(aliquota, f"aliquota[{cat_norm.value}]")
                if aliq_dec < 0 or aliq_dec > Decimal("1"):
                    raise ValidacaoError(
                        f"A alíquota da categoria '{cat_norm.value}' deve estar entre 0 e 1."
                    )
                if cat_norm == CategoriaProduto.LIVROS and aliq_dec != Decimal("0"):
                    raise ValidacaoError(
                        "A categoria 'livros' possui isenção tributária obrigatória (alíquota 0)."
                    )
                config[cat_norm] = aliq_dec

        self._aliquotas: Mapping[CategoriaProduto, Decimal] = MappingProxyType(config)

    @property
    def aliquotas(self) -> Mapping[CategoriaProduto, Decimal]:
        return self._aliquotas

    def obter_aliquota(self, categoria: CategoriaProduto) -> Decimal:
        cat_norm = _normalizar_categoria(categoria)
        return self._aliquotas[cat_norm]


# =============================================================================
# Estruturas de Resumo da Compra
# =============================================================================


@dataclass(frozen=True)
class ResumoItem:
    produto_id: str
    nome: str
    categoria: CategoriaProduto
    quantidade: int
    preco_unitario: Decimal
    peso_unitario_kg: Decimal
    peso_total_kg: Decimal
    subtotal_bruto: Decimal
    desconto_aplicado: Decimal
    subtotal_liquido: Decimal

    def to_dict(self) -> dict[str, object]:
        return {
            "produto_id": self.produto_id,
            "nome": self.nome,
            "categoria": self.categoria.value,
            "quantidade": self.quantidade,
            "preco_unitario": str(self.preco_unitario),
            "peso_unitario_kg": str(self.peso_unitario_kg),
            "peso_total_kg": str(self.peso_total_kg),
            "subtotal_bruto": str(self.subtotal_bruto),
            "desconto_aplicado": str(self.desconto_aplicado),
            "subtotal_liquido": str(self.subtotal_liquido),
        }


@dataclass(frozen=True)
class ResumoDesconto:
    codigo: str
    tipo: TipoDesconto
    exclusivo: bool
    categoria_elegivel: Optional[CategoriaProduto]
    valor_desconto: Decimal
    aplicado: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "codigo": self.codigo,
            "tipo": self.tipo.value,
            "exclusivo": self.exclusivo,
            "categoria_elegivel": (
                self.categoria_elegivel.value if self.categoria_elegivel else None
            ),
            "valor_desconto": str(self.valor_desconto),
            "aplicado": self.aplicado,
        }


@dataclass(frozen=True)
class ResumoImpostoCategoria:
    categoria: CategoriaProduto
    subtotal_bruto: Decimal
    desconto_proporcional: Decimal
    base_calculo: Decimal
    aliquota: Decimal
    valor_imposto: Decimal

    def to_dict(self) -> dict[str, object]:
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
    itens: tuple[ResumoItem, ...]
    subtotal_bruto: Decimal
    descontos_discriminados: tuple[ResumoDesconto, ...]
    total_descontos: Decimal
    subtotal_liquido: Decimal
    impostos_por_categoria: Mapping[CategoriaProduto, ResumoImpostoCategoria]
    total_impostos: Decimal
    peso_total_kg: Decimal
    modalidade_frete: ModalidadeFrete
    valor_frete: Decimal
    frete_gratis: bool
    total_final: Decimal

    def to_dict(self) -> dict[str, object]:
        return {
            "itens": [item.to_dict() for item in self.itens],
            "subtotal_bruto": str(self.subtotal_bruto),
            "descontos_discriminados": [
                desconto.to_dict() for desconto in self.descontos_discriminados
            ],
            "total_descontos": str(self.total_descontos),
            "subtotal_liquido": str(self.subtotal_liquido),
            "impostos_por_categoria": {
                cat.value: resumo.to_dict()
                for cat, resumo in self.impostos_por_categoria.items()
            },
            "total_impostos": str(self.total_impostos),
            "peso_total_kg": str(self.peso_total_kg),
            "modalidade_frete": self.modalidade_frete.value,
            "valor_frete": str(self.valor_frete),
            "frete_gratis": self.frete_gratis,
            "total_final": str(self.total_final),
        }


# =============================================================================
# Carrinho de Compras
# =============================================================================


class CarrinhoCompras:
    """Gerencia itens, cupons de desconto, cálculo de frete, impostos e resumo da compra."""

    def __init__(
        self,
        politica_frete: Optional[PoliticaFrete] = None,
        politica_impostos: Optional[PoliticaImpostos] = None,
        modalidade_frete: Union[ModalidadeFrete, str] = ModalidadeFrete.PADRAO,
    ) -> None:
        self._politica_frete = politica_frete or PoliticaFrete()
        if not isinstance(self._politica_frete, PoliticaFrete):
            raise ValidacaoError("politica_frete deve ser uma instância de PoliticaFrete.")

        self._politica_impostos = politica_impostos or PoliticaImpostos()
        if not isinstance(self._politica_impostos, PoliticaImpostos):
            raise ValidacaoError(
                "politica_impostos deve ser uma instância de PoliticaImpostos."
            )

        self._modalidade_frete = _normalizar_modalidade_frete(modalidade_frete)
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: dict[str, Cupom] = {}

    @property
    def modalidade_frete(self) -> ModalidadeFrete:
        return self._modalidade_frete

    @modalidade_frete.setter
    def modalidade_frete(self, valor: Union[ModalidadeFrete, str]) -> None:
        self._modalidade_frete = _normalizar_modalidade_frete(valor)

    @property
    def itens(self) -> tuple[ItemCarrinho, ...]:
        return tuple(self._itens.values())

    @property
    def cupons_aplicados(self) -> tuple[Cupom, ...]:
        return tuple(self._cupons.values())

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> None:
        if not isinstance(produto, Produto):
            raise ValidacaoError("O item adicionado deve ser uma instância de Produto.")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")

        existente = self._itens.get(produto.id)
        if existente is not None:
            if existente.produto != produto:
                raise ProdutoConflitanteError(
                    f"Já existe um produto distinto no carrinho com o ID '{produto.id}'."
                )
            self._itens[produto.id] = ItemCarrinho(
                produto=produto,
                quantidade=existente.quantidade + qtd,
            )
        else:
            self._itens[produto.id] = ItemCarrinho(produto=produto, quantidade=qtd)

    def atualizar_quantidade(self, produto_id: str, quantidade: int) -> None:
        pid = _validar_texto_nao_vazio(produto_id, "produto_id")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")
        existente = self._itens.get(pid)
        if existente is None:
            raise ItemNaoEncontradoError(f"Produto '{pid}' não encontrado no carrinho.")
        self._itens[pid] = ItemCarrinho(produto=existente.produto, quantidade=qtd)

    def remover_item(self, produto_id: str) -> None:
        pid = _validar_texto_nao_vazio(produto_id, "produto_id")
        if pid not in self._itens:
            raise ItemNaoEncontradoError(f"Produto '{pid}' não encontrado no carrinho.")
        del self._itens[pid]

    def limpar(self) -> None:
        self._itens.clear()
        self._cupons.clear()

    def aplicar_cupom(self, cupom: Cupom) -> None:
        if not isinstance(cupom, Cupom):
            raise ValidacaoError("O cupom informado deve ser uma instância de Cupom.")
        if cupom.codigo in self._cupons:
            raise CupomDuplicadoError(
                f"O cupom '{cupom.codigo}' já foi aplicado ao carrinho."
            )

        if self._cupons:
            if cupom.exclusivo:
                raise ConflitoCupomError(
                    f"O cupom exclusivo '{cupom.codigo}' não pode ser combinado com outros cupons."
                )
            exclusivo_ativo = next(
                (ativo for ativo in self._cupons.values() if ativo.exclusivo), None
            )
            if exclusivo_ativo is not None:
                raise ConflitoCupomError(
                    f"Não é possível aplicar '{cupom.codigo}' enquanto o cupom exclusivo "
                    f"'{exclusivo_ativo.codigo}' estiver ativo."
                )

        subtotal_bruto = self.calcular_subtotal_bruto()
        if (
            cupom.valor_minimo_compra is not None
            and subtotal_bruto < cupom.valor_minimo_compra
        ):
            raise CupomInaplicavelError(
                f"O cupom '{cupom.codigo}' exige valor mínimo de compra de "
                f"R$ {cupom.valor_minimo_compra:.2f}."
            )

        if cupom.categoria_elegivel is not None and not any(
            item.produto.categoria == cupom.categoria_elegivel
            for item in self._itens.values()
        ):
            raise CupomInaplicavelError(
                f"O cupom '{cupom.codigo}' exige ao menos um item da categoria "
                f"'{cupom.categoria_elegivel.value}'."
            )

        self._cupons[cupom.codigo] = cupom

    def remover_cupom(self, codigo: str) -> None:
        codigo_norm = _validar_texto_nao_vazio(codigo, "codigo").upper()
        if codigo_norm not in self._cupons:
            raise CupomError(f"Cupom '{codigo_norm}' não está aplicado ao carrinho.")
        del self._cupons[codigo_norm]

    def calcular_subtotal_bruto(self) -> Decimal:
        total = sum(
            (item.subtotal for item in self._itens.values()),
            Decimal("0.00"),
        )
        return _arredondar_moeda(total)

    def calcular_peso_total(self) -> Decimal:
        return sum(
            (item.peso_total_kg for item in self._itens.values()),
            Decimal("0"),
        )

    def _calcular_descontos(
        self,
        itens: Sequence[ItemCarrinho],
        subtotal_bruto: Decimal,
    ) -> tuple[dict[str, Decimal], tuple[ResumoDesconto, ...]]:
        descontos_por_item = {item.produto.id: Decimal("0.00") for item in itens}
        if not self._cupons:
            return descontos_por_item, ()

        resultados_por_codigo: dict[str, ResumoDesconto] = {}

        # Cupons específicos de categoria são avaliados antes de cupons globais
        # para evitar desperdício do teto elegível quando combinados.
        cupons_ordenados = sorted(
            self._cupons.values(),
            key=lambda c: c.categoria_elegivel is None,
        )

        for cupom in cupons_ordenados:
            if not itens or (
                cupom.valor_minimo_compra is not None
                and subtotal_bruto < cupom.valor_minimo_compra
            ):
                resultados_por_codigo[cupom.codigo] = ResumoDesconto(
                    codigo=cupom.codigo,
                    tipo=cupom.tipo,
                    exclusivo=cupom.exclusivo,
                    categoria_elegivel=cupom.categoria_elegivel,
                    valor_desconto=Decimal("0.00"),
                    aplicado=False,
                )
                continue

            itens_elegiveis = [
                item
                for item in itens
                if cupom.categoria_elegivel is None
                or item.produto.categoria == cupom.categoria_elegivel
            ]
            if not itens_elegiveis:
                resultados_por_codigo[cupom.codigo] = ResumoDesconto(
                    codigo=cupom.codigo,
                    tipo=cupom.tipo,
                    exclusivo=cupom.exclusivo,
                    categoria_elegivel=cupom.categoria_elegivel,
                    valor_desconto=Decimal("0.00"),
                    aplicado=False,
                )
                continue

            chaves = [item.produto.id for item in itens_elegiveis]
            saldos_restantes = {
                item.produto.id: item.subtotal - descontos_por_item[item.produto.id]
                for item in itens_elegiveis
            }
            total_restante = sum(saldos_restantes.values(), Decimal("0.00"))
            if total_restante <= 0:
                resultados_por_codigo[cupom.codigo] = ResumoDesconto(
                    codigo=cupom.codigo,
                    tipo=cupom.tipo,
                    exclusivo=cupom.exclusivo,
                    categoria_elegivel=cupom.categoria_elegivel,
                    valor_desconto=Decimal("0.00"),
                    aplicado=False,
                )
                continue

            if cupom.tipo == TipoDesconto.PERCENTUAL:
                fator = cupom.valor / Decimal("100")
                pesos = {
                    item.produto.id: min(
                        saldos_restantes[item.produto.id], item.subtotal * fator
                    )
                    for item in itens_elegiveis
                }
                desconto_nominal = _arredondar_moeda(sum(pesos.values(), Decimal("0")))
                valor_cupom = min(desconto_nominal, total_restante)
            else:
                pesos = saldos_restantes
                valor_cupom = min(_arredondar_moeda(cupom.valor), total_restante)

            alocacao = _distribuir_proporcionalmente(
                valor_cupom, chaves, pesos, saldos_restantes
            )
            for pid, valor_item in alocacao.items():
                descontos_por_item[pid] += valor_item

            valor_efetivo = sum(alocacao.values(), Decimal("0.00"))
            resultados_por_codigo[cupom.codigo] = ResumoDesconto(
                codigo=cupom.codigo,
                tipo=cupom.tipo,
                exclusivo=cupom.exclusivo,
                categoria_elegivel=cupom.categoria_elegivel,
                valor_desconto=valor_efetivo,
                aplicado=valor_efetivo > 0,
            )

        resumos_descontos = tuple(
            resultados_por_codigo[cupom.codigo] for cupom in self._cupons.values()
        )
        return descontos_por_item, resumos_descontos

    def _calcular_impostos(
        self,
        itens: Sequence[ItemCarrinho],
        descontos_por_item: Mapping[str, Decimal],
    ) -> Mapping[CategoriaProduto, ResumoImpostoCategoria]:
        agrupamento: dict[CategoriaProduto, list[ItemCarrinho]] = {}
        for item in itens:
            agrupamento.setdefault(item.produto.categoria, []).append(item)

        impostos: dict[CategoriaProduto, ResumoImpostoCategoria] = {}
        for categoria, itens_cat in agrupamento.items():
            bruto_cat = _arredondar_moeda(
                sum((item.subtotal for item in itens_cat), Decimal("0.00"))
            )
            desconto_cat = _arredondar_moeda(
                sum(
                    (descontos_por_item[item.produto.id] for item in itens_cat),
                    Decimal("0.00"),
                )
            )
            base_calculo = bruto_cat - desconto_cat
            aliquota = self._politica_impostos.obter_aliquota(categoria)
            valor_imposto = _arredondar_moeda(base_calculo * aliquota)

            impostos[categoria] = ResumoImpostoCategoria(
                categoria=categoria,
                subtotal_bruto=bruto_cat,
                desconto_proporcional=desconto_cat,
                base_calculo=base_calculo,
                aliquota=aliquota,
                valor_imposto=valor_imposto,
            )

        return MappingProxyType(impostos)

    def gerar_resumo(
        self,
        modalidade_frete: Optional[Union[ModalidadeFrete, str]] = None,
    ) -> ResumoCompra:
        modalidade = (
            self._modalidade_frete
            if modalidade_frete is None
            else _normalizar_modalidade_frete(modalidade_frete)
        )
        itens = tuple(self._itens.values())
        subtotal_bruto = self.calcular_subtotal_bruto()
        peso_total_kg = self.calcular_peso_total()

        descontos_por_item, resumos_descontos = self._calcular_descontos(
            itens, subtotal_bruto
        )
        total_descontos = _arredondar_moeda(
            sum((d.valor_desconto for d in resumos_descontos), Decimal("0.00"))
        )
        subtotal_liquido = subtotal_bruto - total_descontos

        resumo_itens = tuple(
            ResumoItem(
                produto_id=item.produto.id,
                nome=item.produto.nome,
                categoria=item.produto.categoria,
                quantidade=item.quantidade,
                preco_unitario=item.produto.preco_unitario,
                peso_unitario_kg=item.produto.peso_kg,
                peso_total_kg=item.peso_total_kg,
                subtotal_bruto=item.subtotal,
                desconto_aplicado=descontos_por_item[item.produto.id],
                subtotal_liquido=item.subtotal - descontos_por_item[item.produto.id],
            )
            for item in itens
        )

        impostos_por_categoria = self._calcular_impostos(itens, descontos_por_item)
        total_impostos = _arredondar_moeda(
            sum(
                (imp.valor_imposto for imp in impostos_por_categoria.values()),
                Decimal("0.00"),
            )
        )

        valor_frete, frete_gratis = self._politica_frete.calcular_frete(
            peso_total_kg=peso_total_kg,
            valor_liquido=subtotal_liquido,
            modalidade=modalidade,
            carrinho_vazio=not itens,
        )

        total_final = _arredondar_moeda(subtotal_liquido + total_impostos + valor_frete)

        return ResumoCompra(
            itens=resumo_itens,
            subtotal_bruto=subtotal_bruto,
            descontos_discriminados=resumos_descontos,
            total_descontos=total_descontos,
            subtotal_liquido=subtotal_liquido,
            impostos_por_categoria=impostos_por_categoria,
            total_impostos=total_impostos,
            peso_total_kg=peso_total_kg,
            modalidade_frete=modalidade,
            valor_frete=valor_frete,
            frete_gratis=frete_gratis,
            total_final=total_final,
        )


if __name__ == "__main__":
    import json

    livro = Produto("P01", "Arquitetura Limpa", Decimal("120.00"), CategoriaProduto.LIVROS, Decimal("0.6"))
    fone = Produto("P02", "Fone Bluetooth", Decimal("250.00"), CategoriaProduto.ELETRONICOS, Decimal("0.4"))
    camisa = Produto("P03", "Camisa Algodão", Decimal("80.00"), CategoriaProduto.VESTUARIO, Decimal("0.3"))

    carrinho = CarrinhoCompras()
    carrinho.adicionar_item(livro, 1)
    carrinho.adicionar_item(fone, 1)
    carrinho.adicionar_item(camisa, 2)

    carrinho.aplicar_cupom(
        Cupom(
            codigo="TECH10",
            tipo=TipoDesconto.PERCENTUAL,
            valor=Decimal("10"),
            exclusivo=False,
            categoria_elegivel=CategoriaProduto.ELETRONICOS,
        )
    )
    carrinho.aplicar_cupom(
        Cupom(
            codigo="BEMVINDO30",
            tipo=TipoDesconto.VALOR_FIXO,
            valor=Decimal("30.00"),
            exclusivo=False,
            valor_minimo_compra=Decimal("200.00"),
        )
    )

    resumo = carrinho.gerar_resumo()
    print(json.dumps(resumo.to_dict(), indent=2, ensure_ascii=False))
