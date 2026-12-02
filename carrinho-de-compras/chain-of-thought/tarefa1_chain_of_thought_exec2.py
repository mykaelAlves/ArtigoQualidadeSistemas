from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from enum import Enum
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union


_CENTAVO = Decimal("0.01")
_CEM = Decimal("100")
_ZERO = Decimal("0")
_ZERO_MOEDA = Decimal("0.00")

ValorNumerico = Union[Decimal, int, float, str]


# ============================================================================
# Exceções de Domínio
# ============================================================================


class CarrinhoError(Exception):
    """Exceção base para erros do domínio de Carrinho de Compras."""


class ValidacaoError(CarrinhoError):
    """Erro lançado quando dados de entrada violam invariantes do domínio."""


class ItemNaoEncontradoError(CarrinhoError):
    """Erro lançado quando o item solicitado não existe no carrinho."""


class ProdutoConflitanteError(CarrinhoError):
    """Erro lançado ao adicionar produto diferente com ID já existente."""


class CupomError(CarrinhoError):
    """Exceção base para erros relacionados a cupons de desconto."""


class CupomDuplicadoError(CupomError):
    """Erro lançado ao tentar aplicar um código de cupom já aplicado."""


class ConflitoCupomError(CupomError):
    """Erro lançado em conflitos entre cupons exclusivos e cumulativos."""


class CupomInelegivelError(CupomError):
    """Erro lançado quando o carrinho não atende às regras do cupom."""


class CupomNaoEncontradoError(CupomError):
    """Erro lançado ao tentar remover um cupom não aplicado ao carrinho."""


class FreteError(CarrinhoError):
    """Erro lançado por configuração inválida ou falha no cálculo de frete."""


# ============================================================================
# Enumerações
# ============================================================================


class CategoriaProduto(str, Enum):
    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(str, Enum):
    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class ModoCupom(str, Enum):
    CUMULATIVO = "cumulativo"
    EXCLUSIVO = "exclusivo"


class ModalidadeFrete(str, Enum):
    PADRAO = "padrao"
    EXPRESSA = "expressa"


# ============================================================================
# Funções Auxiliares de Validação e Precisão Financeira
# ============================================================================


def _validar_texto_nao_vazio(valor: Any, nome_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"{nome_campo} deve ser uma string não vazia.")
    return valor.strip()


def _validar_inteiro_positivo(valor: Any, nome_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise ValidacaoError(f"{nome_campo} deve ser um inteiro positivo.")
    return valor


def _converter_decimal(valor: ValorNumerico, nome_campo: str) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoError(f"{nome_campo} deve ser numérico, não booleano.")
    try:
        if isinstance(valor, Decimal):
            dec = valor
        elif isinstance(valor, (int, float)):
            dec = Decimal(str(valor))
        elif isinstance(valor, str):
            dec = Decimal(valor.strip())
        else:
            raise ValidacaoError(f"{nome_campo} possui tipo inválido.")
    except InvalidOperation as exc:
        raise ValidacaoError(f"{nome_campo} possui formato numérico inválido.") from exc

    if not dec.is_finite():
        raise ValidacaoError(f"{nome_campo} deve ser um número finito.")
    return dec


def _converter_enum(valor: Any, enum_cls: type[Enum], nome_campo: str) -> Any:
    if isinstance(valor, enum_cls):
        return valor
    if isinstance(valor, str):
        normalizado = valor.strip().lower()
        try:
            return enum_cls(normalizado)
        except ValueError as exc:
            raise ValidacaoError(f"{nome_campo} inválido: '{valor}'.") from exc
    raise ValidacaoError(f"{nome_campo} inválido: {valor!r}.")


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(_CENTAVO, rounding=ROUND_HALF_UP)


def _para_centavos(valor: Decimal) -> int:
    return int(_arredondar_moeda(valor) * _CEM)


def _de_centavos(centavos: int) -> Decimal:
    return (Decimal(centavos) / _CEM).quantize(_CENTAVO)


def _alocar_proporcionalmente_centavos(
    total_centavos: int,
    pesos: Sequence[Decimal],
    tetos_centavos: Sequence[int],
) -> List[int]:
    """Distribui um total em centavos proporcionalmente respeitando os tetos."""
    if total_centavos <= 0 or not pesos:
        return [0] * len(pesos)

    soma_pesos = sum(pesos, _ZERO)
    if soma_pesos <= _ZERO:
        return [0] * len(pesos)

    alvo = min(total_centavos, sum(tetos_centavos))
    if alvo <= 0:
        return [0] * len(pesos)

    alocados: List[int] = []
    fracoes: List[Decimal] = []
    alvo_dec = Decimal(alvo)

    for peso, teto in zip(pesos, tetos_centavos):
        if peso <= _ZERO or teto <= 0:
            alocados.append(0)
            fracoes.append(_ZERO)
            continue
        exato = (alvo_dec * peso) / soma_pesos
        inteiro = min(teto, int(exato.to_integral_value(rounding=ROUND_DOWN)))
        alocados.append(inteiro)
        fracoes.append(exato - Decimal(inteiro))

    restante = alvo - sum(alocados)
    while restante > 0:
        elegiveis = [
            i
            for i, teto in enumerate(tetos_centavos)
            if alocados[i] < teto and pesos[i] > _ZERO
        ]
        if not elegiveis:
            break
        elegiveis.sort(key=lambda i: (-fracoes[i], i))
        for i in elegiveis:
            if restante == 0:
                break
            alocados[i] += 1
            restante -= 1

    return alocados


# ============================================================================
# Entidades de Domínio e Estruturas de Resumo
# ============================================================================


@dataclass(frozen=True)
class Produto:
    id: str
    nome: str
    preco: Decimal
    categoria: CategoriaProduto
    peso_kg: Decimal

    def __post_init__(self) -> None:
        id_valido = _validar_texto_nao_vazio(self.id, "id")
        nome_valido = _validar_texto_nao_vazio(self.nome, "nome")
        preco_valido = _converter_decimal(self.preco, "preco")
        peso_valido = _converter_decimal(self.peso_kg, "peso_kg")
        categoria_valida = _converter_enum(
            self.categoria, CategoriaProduto, "categoria"
        )

        if preco_valido < _ZERO:
            raise ValidacaoError("preco não pode ser negativo.")
        if peso_valido < _ZERO:
            raise ValidacaoError("peso_kg não pode ser negativo.")

        object.__setattr__(self, "id", id_valido)
        object.__setattr__(self, "nome", nome_valido)
        object.__setattr__(self, "preco", preco_valido)
        object.__setattr__(self, "peso_kg", peso_valido)
        object.__setattr__(self, "categoria", categoria_valida)


@dataclass(frozen=True)
class ItemCarrinho:
    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ValidacaoError("produto deve ser uma instância de Produto.")
        qtd_valida = _validar_inteiro_positivo(self.quantidade, "quantidade")
        object.__setattr__(self, "quantidade", qtd_valida)

    @property
    def subtotal_bruto(self) -> Decimal:
        return _arredondar_moeda(self.produto.preco * self.quantidade)

    @property
    def peso_total_kg(self) -> Decimal:
        return self.produto.peso_kg * self.quantidade


@dataclass(frozen=True)
class Cupom:
    codigo: str
    tipo: TipoDesconto
    valor: ValorNumerico
    modo: ModoCupom = ModoCupom.CUMULATIVO
    valor_minimo: ValorNumerico = _ZERO_MOEDA
    categoria_elegivel: Optional[CategoriaProduto] = None

    def __post_init__(self) -> None:
        codigo_valido = _validar_texto_nao_vazio(self.codigo, "codigo").upper()
        tipo_valido = _converter_enum(self.tipo, TipoDesconto, "tipo")
        modo_valido = _converter_enum(self.modo, ModoCupom, "modo")
        valor_dec = _converter_decimal(self.valor, "valor")
        minimo_dec = _arredondar_moeda(
            _converter_decimal(self.valor_minimo, "valor_minimo")
        )

        if tipo_valido == TipoDesconto.PERCENTUAL:
            if valor_dec <= _ZERO or valor_dec > _CEM:
                raise ValidacaoError(
                    "valor de cupom percentual deve estar entre 0 (exclusivo) e 100."
                )
        else:
            if valor_dec <= _ZERO:
                raise ValidacaoError(
                    "valor de cupom de valor fixo deve ser maior que zero."
                )
            valor_dec = _arredondar_moeda(valor_dec)

        if minimo_dec < _ZERO:
            raise ValidacaoError("valor_minimo do cupom não pode ser negativo.")

        categoria_valida: Optional[CategoriaProduto] = None
        if self.categoria_elegivel is not None:
            categoria_valida = _converter_enum(
                self.categoria_elegivel, CategoriaProduto, "categoria_elegivel"
            )

        object.__setattr__(self, "codigo", codigo_valido)
        object.__setattr__(self, "tipo", tipo_valido)
        object.__setattr__(self, "modo", modo_valido)
        object.__setattr__(self, "valor", valor_dec)
        object.__setattr__(self, "valor_minimo", minimo_dec)
        object.__setattr__(self, "categoria_elegivel", categoria_valida)

    @property
    def eh_exclusivo(self) -> bool:
        return self.modo == ModoCupom.EXCLUSIVO

    @property
    def eh_cumulativo(self) -> bool:
        return self.modo == ModoCupom.CUMULATIVO


@dataclass(frozen=True)
class FaixaPeso:
    peso_max_kg: Optional[Decimal]
    valor: Decimal

    def __post_init__(self) -> None:
        peso_max: Optional[Decimal] = None
        if self.peso_max_kg is not None:
            peso_max = _converter_decimal(self.peso_max_kg, "peso_max_kg")
            if peso_max <= _ZERO:
                raise ValidacaoError("peso_max_kg deve ser maior que zero.")

        valor_dec = _arredondar_moeda(_converter_decimal(self.valor, "valor"))
        if valor_dec < _ZERO:
            raise ValidacaoError("valor da faixa de frete não pode ser negativo.")

        object.__setattr__(self, "peso_max_kg", peso_max)
        object.__setattr__(self, "valor", valor_dec)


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

    def to_dict(self) -> Dict[str, Any]:
        return {
            "produto_id": self.produto_id,
            "nome": self.nome,
            "categoria": self.categoria.value,
            "quantidade": self.quantidade,
            "preco_unitario": self.preco_unitario,
            "peso_unitario_kg": self.peso_unitario_kg,
            "peso_total_kg": self.peso_total_kg,
            "subtotal_bruto": self.subtotal_bruto,
            "desconto_aplicado": self.desconto_aplicado,
            "subtotal_liquido": self.subtotal_liquido,
        }


@dataclass(frozen=True)
class ResumoDesconto:
    codigo: str
    tipo: TipoDesconto
    modo: ModoCupom
    valor_configurado: Decimal
    categoria_elegivel: Optional[CategoriaProduto]
    valor_desconto: Decimal
    elegivel: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "codigo": self.codigo,
            "tipo": self.tipo.value,
            "modo": self.modo.value,
            "valor_configurado": self.valor_configurado,
            "categoria_elegivel": (
                self.categoria_elegivel.value
                if self.categoria_elegivel is not None
                else None
            ),
            "valor_desconto": self.valor_desconto,
            "elegivel": self.elegivel,
        }


@dataclass(frozen=True)
class ResumoImpostoCategoria:
    categoria: CategoriaProduto
    subtotal_bruto: Decimal
    desconto_proporcional: Decimal
    base_calculo_liquida: Decimal
    aliquota: Decimal
    valor_imposto: Decimal
    isento: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "categoria": self.categoria.value,
            "subtotal_bruto": self.subtotal_bruto,
            "desconto_proporcional": self.desconto_proporcional,
            "base_calculo_liquida": self.base_calculo_liquida,
            "aliquota": self.aliquota,
            "valor_imposto": self.valor_imposto,
            "isento": self.isento,
        }


@dataclass(frozen=True)
class ResumoCompra:
    itens: Tuple[ResumoItem, ...]
    peso_total_kg: Decimal
    subtotal_bruto: Decimal
    descontos: Tuple[ResumoDesconto, ...]
    desconto_total: Decimal
    subtotal_liquido: Decimal
    impostos_por_categoria: Dict[CategoriaProduto, ResumoImpostoCategoria]
    total_impostos: Decimal
    modalidade_frete: ModalidadeFrete
    frete_gratis: bool
    valor_frete: Decimal
    total_final: Decimal

    def to_dict(self) -> Dict[str, Any]:
        return {
            "itens": [item.to_dict() for item in self.itens],
            "peso_total_kg": self.peso_total_kg,
            "subtotal_bruto": self.subtotal_bruto,
            "descontos": [desc.to_dict() for desc in self.descontos],
            "desconto_total": self.desconto_total,
            "subtotal_liquido": self.subtotal_liquido,
            "impostos_por_categoria": {
                cat.value: imp.to_dict()
                for cat, imp in self.impostos_por_categoria.items()
            },
            "total_impostos": self.total_impostos,
            "modalidade_frete": self.modalidade_frete.value,
            "frete_gratis": self.frete_gratis,
            "valor_frete": self.valor_frete,
            "total_final": self.total_final,
        }


# ============================================================================
# Calculadoras de Frete e Impostos
# ============================================================================


class CalculadoraFrete:
    """Calcula frete por faixas de peso, modalidade e política de frete grátis."""

    FAIXAS_PADRAO_DEFAULT: Tuple[FaixaPeso, ...] = (
        FaixaPeso(Decimal("1.0"), Decimal("15.00")),
        FaixaPeso(Decimal("5.0"), Decimal("25.00")),
        FaixaPeso(Decimal("10.0"), Decimal("40.00")),
        FaixaPeso(None, Decimal("60.00")),
    )
    FAIXAS_EXPRESSA_DEFAULT: Tuple[FaixaPeso, ...] = (
        FaixaPeso(Decimal("1.0"), Decimal("30.00")),
        FaixaPeso(Decimal("5.0"), Decimal("45.00")),
        FaixaPeso(Decimal("10.0"), Decimal("70.00")),
        FaixaPeso(None, Decimal("100.00")),
    )

    def __init__(
        self,
        faixas_por_modalidade: Optional[
            Mapping[ModalidadeFrete, Sequence[FaixaPeso]]
        ] = None,
        valor_minimo_frete_gratis: ValorNumerico = Decimal("200.00"),
        taxa_kg_excedente: Optional[ValorNumerico] = None,
    ) -> None:
        minimo_gratis = _arredondar_moeda(
            _converter_decimal(valor_minimo_frete_gratis, "valor_minimo_frete_gratis")
        )
        if minimo_gratis < _ZERO:
            raise ValidacaoError("valor_minimo_frete_gratis não pode ser negativo.")

        taxa_extra: Optional[Decimal] = None
        if taxa_kg_excedente is not None:
            taxa_extra = _converter_decimal(taxa_kg_excedente, "taxa_kg_excedente")
            if taxa_extra < _ZERO:
                raise ValidacaoError("taxa_kg_excedente não pode ser negativa.")

        origem_faixas = (
            dict(faixas_por_modalidade)
            if faixas_por_modalidade is not None
            else {
                ModalidadeFrete.PADRAO: self.FAIXAS_PADRAO_DEFAULT,
                ModalidadeFrete.EXPRESSA: self.FAIXAS_EXPRESSA_DEFAULT,
            }
        )

        self._faixas: Dict[ModalidadeFrete, Tuple[FaixaPeso, ...]] = {}
        for modalidade in ModalidadeFrete:
            if modalidade not in origem_faixas:
                raise FreteError(
                    f"Faixas de peso não configuradas para modalidade '{modalidade.value}'."
                )
            faixas = self._validar_faixas(origem_faixas[modalidade], taxa_extra)
            self._faixas[modalidade] = faixas

        self._valor_minimo_frete_gratis = minimo_gratis
        self._taxa_kg_excedente = taxa_extra

    @staticmethod
    def _validar_faixas(
        faixas: Sequence[FaixaPeso], taxa_extra: Optional[Decimal]
    ) -> Tuple[FaixaPeso, ...]:
        if not faixas:
            raise FreteError("Deve haver pelo menos uma faixa de peso configurada.")

        faixas_finitas = [f for f in faixas if f.peso_max_kg is not None]
        faixas_abertas = [f for f in faixas if f.peso_max_kg is None]

        if len(faixas_abertas) > 1:
            raise FreteError("Permite-se no máximo uma faixa de peso sem limite superior.")
        if not faixas_abertas and taxa_extra is None:
            raise FreteError(
                "Configure uma faixa sem limite superior ou taxa_kg_excedente."
            )

        faixas_ordenadas = sorted(faixas_finitas, key=lambda f: f.peso_max_kg)  # type: ignore[arg-type, return-value]
        for i in range(1, len(faixas_ordenadas)):
            if faixas_ordenadas[i].peso_max_kg == faixas_ordenadas[i - 1].peso_max_kg:
                raise FreteError("Não são permitidos limites de peso duplicados.")

        return tuple(faixas_ordenadas + faixas_abertas)

    @property
    def valor_minimo_frete_gratis(self) -> Decimal:
        return self._valor_minimo_frete_gratis

    def calcular_frete(
        self,
        peso_total_kg: ValorNumerico,
        modalidade: Union[ModalidadeFrete, str],
        valor_liquido: ValorNumerico,
        possui_itens: bool = True,
    ) -> Tuple[Decimal, bool]:
        """Retorna (valor_frete, frete_gratis) conforme peso, modalidade e valor líquido."""
        peso = _converter_decimal(peso_total_kg, "peso_total_kg")
        liquido = _arredondar_moeda(_converter_decimal(valor_liquido, "valor_liquido"))
        mod = _converter_enum(modalidade, ModalidadeFrete, "modalidade")

        if peso < _ZERO:
            raise ValidacaoError("peso_total_kg não pode ser negativo.")
        if liquido < _ZERO:
            raise ValidacaoError("valor_liquido não pode ser negativo.")

        if not possui_itens:
            return _ZERO_MOEDA, False

        # Frete grátis na modalidade padrão quando valor líquido atinge/supera o mínimo.
        if mod == ModalidadeFrete.PADRAO and liquido >= self._valor_minimo_frete_gratis:
            return _ZERO_MOEDA, True

        faixas = self._faixas[mod]
        for faixa in faixas:
            if faixa.peso_max_kg is None or peso <= faixa.peso_max_kg:
                return faixa.valor, False

        ultima_finita = faixas[-1]
        if (
            ultima_finita.peso_max_kg is not None
            and self._taxa_kg_excedente is not None
        ):
            excedente = peso - ultima_finita.peso_max_kg
            valor_total = _arredondar_moeda(
                ultima_finita.valor + excedente * self._taxa_kg_excedente
            )
            return valor_total, False

        raise FreteError("Não foi possível enquadrar o peso total nas faixas de frete.")


class CalculadoraImpostos:
    """Calcula impostos discriminados por categoria considerando isenção de livros."""

    ALIQUOTAS_PADRAO: Dict[CategoriaProduto, Decimal] = {
        CategoriaProduto.ALIMENTOS: Decimal("0.07"),
        CategoriaProduto.VESTUARIO: Decimal("0.12"),
        CategoriaProduto.ELETRONICOS: Decimal("0.18"),
        CategoriaProduto.LIVROS: Decimal("0.00"),
    }

    def __init__(
        self,
        aliquotas: Optional[Mapping[CategoriaProduto, ValorNumerico]] = None,
    ) -> None:
        configuradas: Dict[CategoriaProduto, Decimal] = dict(self.ALIQUOTAS_PADRAO)
        if aliquotas is not None:
            for chave, valor in aliquotas.items():
                categoria = _converter_enum(chave, CategoriaProduto, "categoria")
                aliquota = _converter_decimal(valor, f"aliquota[{categoria.value}]")
                if aliquota < _ZERO or aliquota > Decimal("1"):
                    raise ValidacaoError(
                        f"Alíquota de '{categoria.value}' deve estar entre 0 e 1."
                    )
                if categoria == CategoriaProduto.LIVROS and aliquota != _ZERO:
                    raise ValidacaoError(
                        "A categoria 'livros' possui isenção tributária obrigatória (alíquota 0)."
                    )
                configuradas[categoria] = aliquota

        self._aliquotas = configuradas

    def obter_aliquota(self, categoria: CategoriaProduto) -> Decimal:
        cat = _converter_enum(categoria, CategoriaProduto, "categoria")
        return self._aliquotas[cat]

    def calcular_por_categoria(
        self,
        itens_com_desconto: Sequence[Tuple[ItemCarrinho, Decimal]],
    ) -> Dict[CategoriaProduto, ResumoImpostoCategoria]:
        agregado_bruto: Dict[CategoriaProduto, Decimal] = {}
        agregado_desconto: Dict[CategoriaProduto, Decimal] = {}

        for item, desconto in itens_com_desconto:
            cat = item.produto.categoria
            agregado_bruto[cat] = agregado_bruto.get(cat, _ZERO_MOEDA) + item.subtotal_bruto
            agregado_desconto[cat] = agregado_desconto.get(cat, _ZERO_MOEDA) + desconto

        resultado: Dict[CategoriaProduto, ResumoImpostoCategoria] = {}
        for categoria in CategoriaProduto:
            if categoria not in agregado_bruto:
                continue
            bruto = _arredondar_moeda(agregado_bruto[categoria])
            desconto = _arredondar_moeda(agregado_desconto[categoria])
            base_liquida = max(_ZERO_MOEDA, bruto - desconto)
            aliquota = self._aliquotas[categoria]
            isento = aliquota == _ZERO
            valor_imposto = (
                _ZERO_MOEDA if isento else _arredondar_moeda(base_liquida * aliquota)
            )
            resultado[categoria] = ResumoImpostoCategoria(
                categoria=categoria,
                subtotal_bruto=bruto,
                desconto_proporcional=desconto,
                base_calculo_liquida=base_liquida,
                aliquota=aliquota,
                valor_imposto=valor_imposto,
                isento=isento,
            )
        return resultado


# ============================================================================
# Carrinho de Compras
# ============================================================================


class CarrinhoDeCompras:
    """Gerencia itens, cupons cumulativos/exclusivos, frete, impostos e resumo."""

    def __init__(
        self,
        calculadora_frete: Optional[CalculadoraFrete] = None,
        calculadora_impostos: Optional[CalculadoraImpostos] = None,
        modalidade_frete: Union[ModalidadeFrete, str] = ModalidadeFrete.PADRAO,
    ) -> None:
        self._calculadora_frete = (
            calculadora_frete
            if calculadora_frete is not None
            else CalculadoraFrete()
        )
        self._calculadora_impostos = (
            calculadora_impostos
            if calculadora_impostos is not None
            else CalculadoraImpostos()
        )
        self._modalidade_frete = _converter_enum(
            modalidade_frete, ModalidadeFrete, "modalidade_frete"
        )
        self._itens: Dict[str, ItemCarrinho] = {}
        self._cupons: List[Cupom] = []

    @property
    def itens(self) -> Tuple[ItemCarrinho, ...]:
        return tuple(self._itens.values())

    @property
    def cupons(self) -> Tuple[Cupom, ...]:
        return tuple(self._cupons)

    @property
    def modalidade_frete(self) -> ModalidadeFrete:
        return self._modalidade_frete

    def definir_modalidade_frete(
        self, modalidade: Union[ModalidadeFrete, str]
    ) -> None:
        self._modalidade_frete = _converter_enum(
            modalidade, ModalidadeFrete, "modalidade"
        )

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> None:
        if not isinstance(produto, Produto):
            raise ValidacaoError("produto deve ser uma instância de Produto.")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")

        existente = self._itens.get(produto.id)
        if existente is not None:
            if existente.produto != produto:
                raise ProdutoConflitanteError(
                    f"Já existe um produto distinto com id '{produto.id}' no carrinho."
                )
            self._itens[produto.id] = ItemCarrinho(
                produto=existente.produto,
                quantidade=existente.quantidade + qtd,
            )
            return

        self._itens[produto.id] = ItemCarrinho(produto=produto, quantidade=qtd)

    def atualizar_quantidade(self, produto_id: str, quantidade: int) -> None:
        pid = _validar_texto_nao_vazio(produto_id, "produto_id")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")
        existente = self._itens.get(pid)
        if existente is None:
            raise ItemNaoEncontradoError(
                f"Produto '{pid}' não encontrado no carrinho."
            )
        self._itens[pid] = ItemCarrinho(produto=existente.produto, quantidade=qtd)

    def remover_item(self, produto_id: str) -> None:
        pid = _validar_texto_nao_vazio(produto_id, "produto_id")
        if pid not in self._itens:
            raise ItemNaoEncontradoError(
                f"Produto '{pid}' não encontrado no carrinho."
            )
        del self._itens[pid]

    def obter_item(self, produto_id: str) -> ItemCarrinho:
        pid = _validar_texto_nao_vazio(produto_id, "produto_id")
        item = self._itens.get(pid)
        if item is None:
            raise ItemNaoEncontradoError(
                f"Produto '{pid}' não encontrado no carrinho."
            )
        return item

    def limpar(self) -> None:
        self._itens.clear()
        self._cupons.clear()

    def calcular_subtotal(self) -> Decimal:
        total = sum(
            (item.subtotal_bruto for item in self._itens.values()), _ZERO_MOEDA
        )
        return _arredondar_moeda(total)

    def calcular_peso_total(self) -> Decimal:
        return sum((item.peso_total_kg for item in self._itens.values()), _ZERO)

    def aplicar_cupom(self, cupom: Cupom) -> None:
        if not isinstance(cupom, Cupom):
            raise ValidacaoError("cupom deve ser uma instância de Cupom.")

        if any(c.codigo == cupom.codigo for c in self._cupons):
            raise CupomDuplicadoError(
                f"O cupom '{cupom.codigo}' já foi aplicado ao carrinho."
            )

        if any(c.eh_exclusivo for c in self._cupons):
            raise ConflitoCupomError(
                "Não é possível aplicar outro cupom quando já existe um cupom exclusivo."
            )

        if cupom.eh_exclusivo and self._cupons:
            raise ConflitoCupomError(
                f"O cupom exclusivo '{cupom.codigo}' não pode ser combinado com outros cupons."
            )

        if not self._itens:
            raise CupomInelegivelError(
                "Não é possível aplicar cupom em um carrinho vazio."
            )

        subtotal = self.calcular_subtotal()
        if subtotal < cupom.valor_minimo:
            raise CupomInelegivelError(
                f"Cupom '{cupom.codigo}' exige compra mínima de {cupom.valor_minimo}."
            )

        if cupom.categoria_elegivel is not None and not any(
            item.produto.categoria == cupom.categoria_elegivel
            for item in self._itens.values()
        ):
            raise CupomInelegivelError(
                f"Cupom '{cupom.codigo}' exige itens da categoria "
                f"'{cupom.categoria_elegivel.value}'."
            )

        self._cupons.append(cupom)

    def remover_cupom(self, codigo: str) -> None:
        cod = _validar_texto_nao_vazio(codigo, "codigo").upper()
        for indice, cupom in enumerate(self._cupons):
            if cupom.codigo == cod:
                del self._cupons[indice]
                return
        raise CupomNaoEncontradoError(
            f"Cupom '{cod}' não está aplicado ao carrinho."
        )

    def _calcular_distribuicao_descontos(
        self,
    ) -> Tuple[List[ResumoDesconto], Dict[str, Decimal]]:
        """Calcula descontos por cupom e os rateia proporcionalmente entre os itens."""
        itens_lista = list(self._itens.values())
        subtotal_bruto = self.calcular_subtotal()

        restante_centavos: Dict[str, int] = {
            item.produto.id: _para_centavos(item.subtotal_bruto)
            for item in itens_lista
        }
        desconto_por_item_centavos: Dict[str, int] = {
            item.produto.id: 0 for item in itens_lista
        }
        resumos_desconto: List[ResumoDesconto] = []

        for cupom in self._cupons:
            elegiveis = [
                item
                for item in itens_lista
                if cupom.categoria_elegivel is None
                or item.produto.categoria == cupom.categoria_elegivel
            ]
            tetos = [restante_centavos[item.produto.id] for item in elegiveis]
            teto_total_centavos = sum(tetos)

            if (
                not elegiveis
                or subtotal_bruto < cupom.valor_minimo
                or teto_total_centavos <= 0
            ):
                resumos_desconto.append(
                    ResumoDesconto(
                        codigo=cupom.codigo,
                        tipo=cupom.tipo,
                        modo=cupom.modo,
                        valor_configurado=cupom.valor,
                        categoria_elegivel=cupom.categoria_elegivel,
                        valor_desconto=_ZERO_MOEDA,
                        elegivel=False,
                    )
                )
                continue

            if cupom.tipo == TipoDesconto.PERCENTUAL:
                fator = cupom.valor / _CEM
                pesos = [
                    min(
                        _de_centavos(restante_centavos[item.produto.id]),
                        item.subtotal_bruto * fator,
                    )
                    for item in elegiveis
                ]
                desconto_cupom_centavos = min(
                    teto_total_centavos,
                    _para_centavos(sum(pesos, _ZERO)),
                )
            else:
                pesos = [
                    _de_centavos(restante_centavos[item.produto.id])
                    for item in elegiveis
                ]
                desconto_cupom_centavos = min(
                    teto_total_centavos,
                    _para_centavos(cupom.valor),
                )

            alocados = _alocar_proporcionalmente_centavos(
                desconto_cupom_centavos, pesos, tetos
            )
            for item, valor_centavos in zip(elegiveis, alocados):
                pid = item.produto.id
                restante_centavos[pid] -= valor_centavos
                desconto_por_item_centavos[pid] += valor_centavos

            resumos_desconto.append(
                ResumoDesconto(
                    codigo=cupom.codigo,
                    tipo=cupom.tipo,
                    modo=cupom.modo,
                    valor_configurado=cupom.valor,
                    categoria_elegivel=cupom.categoria_elegivel,
                    valor_desconto=_de_centavos(sum(alocados)),
                    elegivel=True,
                )
            )

        desconto_por_item = {
            pid: _de_centavos(centavos)
            for pid, centavos in desconto_por_item_centavos.items()
        }
        return resumos_desconto, desconto_por_item

    def calcular_desconto_total(self) -> Decimal:
        resumos_desconto, _ = self._calcular_distribuicao_descontos()
        total = sum((d.valor_desconto for d in resumos_desconto), _ZERO_MOEDA)
        return _arredondar_moeda(total)

    def calcular_impostos(self) -> Dict[CategoriaProduto, ResumoImpostoCategoria]:
        _, desconto_por_item = self._calcular_distribuicao_descontos()
        pares = [
            (item, desconto_por_item[item.produto.id])
            for item in self._itens.values()
        ]
        return self._calculadora_impostos.calcular_por_categoria(pares)

    def calcular_frete(
        self, modalidade: Optional[Union[ModalidadeFrete, str]] = None
    ) -> Decimal:
        mod = (
            self._modalidade_frete
            if modalidade is None
            else _converter_enum(modalidade, ModalidadeFrete, "modalidade")
        )
        subtotal_liquido = self.calcular_subtotal() - self.calcular_desconto_total()
        valor_frete, _ = self._calculadora_frete.calcular_frete(
            peso_total_kg=self.calcular_peso_total(),
            modalidade=mod,
            valor_liquido=max(_ZERO_MOEDA, subtotal_liquido),
            possui_itens=bool(self._itens),
        )
        return valor_frete

    def gerar_resumo(
        self, modalidade_frete: Optional[Union[ModalidadeFrete, str]] = None
    ) -> ResumoCompra:
        mod = (
            self._modalidade_frete
            if modalidade_frete is None
            else _converter_enum(modalidade_frete, ModalidadeFrete, "modalidade_frete")
        )

        subtotal_bruto = self.calcular_subtotal()
        peso_total_kg = self.calcular_peso_total()
        resumos_desconto, desconto_por_item = self._calcular_distribuicao_descontos()
        desconto_total = _arredondar_moeda(
            sum((d.valor_desconto for d in resumos_desconto), _ZERO_MOEDA)
        )
        subtotal_liquido = max(_ZERO_MOEDA, subtotal_bruto - desconto_total)

        itens_resumo: List[ResumoItem] = []
        pares_imposto: List[Tuple[ItemCarrinho, Decimal]] = []
        for item in self._itens.values():
            desconto_item = desconto_por_item[item.produto.id]
            liquido_item = max(_ZERO_MOEDA, item.subtotal_bruto - desconto_item)
            itens_resumo.append(
                ResumoItem(
                    produto_id=item.produto.id,
                    nome=item.produto.nome,
                    categoria=item.produto.categoria,
                    quantidade=item.quantidade,
                    preco_unitario=item.produto.preco,
                    peso_unitario_kg=item.produto.peso_kg,
                    peso_total_kg=item.peso_total_kg,
                    subtotal_bruto=item.subtotal_bruto,
                    desconto_aplicado=desconto_item,
                    subtotal_liquido=liquido_item,
                )
            )
            pares_imposto.append((item, desconto_item))

        impostos_por_categoria = self._calculadora_impostos.calcular_por_categoria(
            pares_imposto
        )
        total_impostos = _arredondar_moeda(
            sum(
                (imp.valor_imposto for imp in impostos_por_categoria.values()),
                _ZERO_MOEDA,
            )
        )

        valor_frete, frete_gratis = self._calculadora_frete.calcular_frete(
            peso_total_kg=peso_total_kg,
            modalidade=mod,
            valor_liquido=subtotal_liquido,
            possui_itens=bool(self._itens),
        )

        total_final = _arredondar_moeda(
            subtotal_liquido + total_impostos + valor_frete
        )

        return ResumoCompra(
            itens=tuple(itens_resumo),
            peso_total_kg=peso_total_kg,
            subtotal_bruto=subtotal_bruto,
            descontos=tuple(resumos_desconto),
            desconto_total=desconto_total,
            subtotal_liquido=subtotal_liquido,
            impostos_por_categoria=impostos_por_categoria,
            total_impostos=total_impostos,
            modalidade_frete=mod,
            frete_gratis=frete_gratis,
            valor_frete=valor_frete,
            total_final=total_final,
        )


if __name__ == "__main__":
    import json

    carrinho = CarrinhoDeCompras()
    carrinho.adicionar_item(
        Produto("P01", "Notebook", Decimal("3000.00"), CategoriaProduto.ELETRONICOS, Decimal("2.20")),
        quantidade=1,
    )
    carrinho.adicionar_item(
        Produto("P02", "Arquitetura Limpa", Decimal("120.00"), CategoriaProduto.LIVROS, Decimal("0.60")),
        quantidade=2,
    )
    carrinho.adicionar_item(
        Produto("P03", "Camiseta", Decimal("80.00"), CategoriaProduto.VESTUARIO, Decimal("0.30")),
        quantidade=1,
    )

    carrinho.aplicar_cupom(
        Cupom("PROMO10", TipoDesconto.PERCENTUAL, Decimal("10"), ModoCupom.CUMULATIVO, Decimal("100.00"))
    )
    carrinho.aplicar_cupom(
        Cupom("LIVRO20", TipoDesconto.VALOR_FIXO, Decimal("20.00"), ModoCupom.CUMULATIVO, categoria_elegivel=CategoriaProduto.LIVROS)
    )

    resumo = carrinho.gerar_resumo()
    print(json.dumps(resumo.to_dict(), indent=2, ensure_ascii=False, default=str))
