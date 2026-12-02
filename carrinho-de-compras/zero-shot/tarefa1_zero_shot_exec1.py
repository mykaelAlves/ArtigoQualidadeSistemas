"""Sistema de Carrinho de Compras utilizando programação orientada a objetos."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_UP
from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

CENTAVO = Decimal("0.01")
ZERO = Decimal("0.00")
CEM = Decimal("100")

ValorNumerico = Union[Decimal, int, float, str]


class ErroCarrinho(Exception):
    """Exceção base para erros do sistema de carrinho de compras."""


class ErroValidacao(ErroCarrinho, ValueError):
    """Erro lançado quando há violação de regras de validação de dados."""


class ItemNaoEncontradoError(ErroCarrinho, KeyError):
    """Erro lançado quando o item informado não está presente no carrinho."""

    def __str__(self) -> str:
        return Exception.__str__(self)


class ErroCupom(ErroCarrinho, ValueError):
    """Erro lançado em operações inválidas envolvendo cupons de desconto."""


class _TextoEnum(str, Enum):
    """Enum baseado em texto com comparação, hash e formatação compatíveis com str."""

    def __str__(self) -> str:
        return self.value

    def __format__(self, format_spec: str) -> str:
        return format(self.value, format_spec)

    def __eq__(self, other: object) -> bool:
        if type(self) is type(other):
            return self is other
        if isinstance(other, Enum):
            return False
        if isinstance(other, str):
            return self.value == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.value)


class CategoriaProduto(_TextoEnum):
    """Categorias padrão suportadas para produtos."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"


class TipoDesconto(_TextoEnum):
    """Tipos suportados de cupom de desconto."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"


class ModalidadeFrete(_TextoEnum):
    """Modalidades de entrega disponíveis."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"


def _para_decimal(valor: ValorNumerico, nome_campo: str) -> Decimal:
    if isinstance(valor, bool):
        raise TypeError(f"{nome_campo} não pode ser booleano.")
    if isinstance(valor, Decimal):
        convertido = valor
    elif isinstance(valor, int):
        convertido = Decimal(valor)
    elif isinstance(valor, (float, str)):
        try:
            convertido = Decimal(str(valor).strip())
        except InvalidOperation as exc:
            raise ErroValidacao(f"{nome_campo} inválido: {valor!r}.") from exc
    else:
        raise TypeError(
            f"{nome_campo} deve ser numérico ou string numérica, recebido {type(valor).__name__}."
        )

    if not convertido.is_finite():
        raise ErroValidacao(f"{nome_campo} deve ser um número finito.")
    return convertido


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


def _normalizar_moeda_exata(valor: Decimal) -> Decimal:
    arredondado = _arredondar_moeda(valor)
    return arredondado if arredondado == valor else valor


def _validar_inteiro_positivo(valor: Any, nome_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise TypeError(f"{nome_campo} deve ser um número inteiro.")
    if valor <= 0:
        raise ErroValidacao(f"{nome_campo} deve ser um inteiro positivo.")
    return valor


def _validar_texto_nao_vazio(valor: Any, nome_campo: str) -> str:
    if not isinstance(valor, str):
        raise TypeError(f"{nome_campo} deve ser uma string.")
    texto = valor.strip()
    if not texto:
        raise ErroValidacao(f"{nome_campo} não pode ser vazio.")
    return texto


def _normalizar_categoria(categoria: Union[CategoriaProduto, str]) -> Union[CategoriaProduto, str]:
    if isinstance(categoria, CategoriaProduto):
        return categoria
    texto = _validar_texto_nao_vazio(categoria, "categoria").lower()
    try:
        return CategoriaProduto(texto)
    except ValueError:
        return texto


def _normalizar_tipo_desconto(tipo: Union[TipoDesconto, str]) -> TipoDesconto:
    if isinstance(tipo, TipoDesconto):
        return tipo
    texto = _validar_texto_nao_vazio(tipo, "tipo").lower().replace(" ", "_")
    try:
        return TipoDesconto(texto)
    except ValueError as exc:
        raise ErroValidacao(f"Tipo de desconto inválido: {tipo!r}.") from exc


def _normalizar_modalidade_frete(modalidade: Union[ModalidadeFrete, str]) -> ModalidadeFrete:
    if isinstance(modalidade, ModalidadeFrete):
        return modalidade
    texto = _validar_texto_nao_vazio(modalidade, "modalidade").lower().replace("ã", "a")
    try:
        return ModalidadeFrete(texto)
    except ValueError as exc:
        raise ErroValidacao(f"Modalidade de frete inválida: {modalidade!r}.") from exc


def _distribuir_proporcionalmente(
    valor_total: Decimal,
    pesos: Dict[str, Decimal],
    limites: Dict[str, Decimal],
) -> Dict[str, Decimal]:
    """Distribui um valor monetário proporcionalmente respeitando limites e centavos exatos."""
    resultado = {chave: ZERO for chave in limites}
    ativos = [
        chave
        for chave, peso in pesos.items()
        if peso > ZERO and limites.get(chave, ZERO) > ZERO
    ]
    if valor_total <= ZERO or not ativos:
        return resultado

    capacidade = sum((limites[chave] for chave in ativos), ZERO)
    alvo = min(_arredondar_moeda(valor_total), capacidade)
    if alvo <= ZERO:
        return resultado

    soma_pesos = sum((pesos[chave] for chave in ativos), ZERO)
    restos: Dict[str, Decimal] = {}
    for chave in ativos:
        bruto = (alvo * pesos[chave]) / soma_pesos
        piso = min(limites[chave], bruto.quantize(CENTAVO, rounding=ROUND_DOWN))
        resultado[chave] = piso
        restos[chave] = bruto - piso

    centavos_restantes = int((alvo - sum(resultado.values(), ZERO)) / CENTAVO)
    while centavos_restantes > 0:
        elegiveis = sorted(
            (chave for chave in ativos if resultado[chave] + CENTAVO <= limites[chave]),
            key=lambda chave: (-restos[chave], chave),
        )
        if not elegiveis:
            break
        for chave in elegiveis:
            if centavos_restantes <= 0:
                break
            resultado[chave] += CENTAVO
            restos[chave] = ZERO
            centavos_restantes -= 1

    return resultado


@dataclass(frozen=True)
class Produto:
    """Representa um produto comercializável."""

    identificador: str
    nome: str
    preco_unitario: ValorNumerico
    categoria: Union[CategoriaProduto, str]
    peso_kg: ValorNumerico

    def __post_init__(self) -> None:
        identificador = _validar_texto_nao_vazio(self.identificador, "identificador")
        nome = _validar_texto_nao_vazio(self.nome, "nome")
        preco = _para_decimal(self.preco_unitario, "preco_unitario")
        if preco < ZERO:
            raise ErroValidacao("O preço unitário do produto não pode ser negativo.")
        peso = _para_decimal(self.peso_kg, "peso_kg")
        if peso < ZERO:
            raise ErroValidacao("O peso do produto não pode ser negativo.")
        categoria = _normalizar_categoria(self.categoria)

        object.__setattr__(self, "identificador", identificador)
        object.__setattr__(self, "nome", nome)
        object.__setattr__(self, "preco_unitario", _normalizar_moeda_exata(preco))
        object.__setattr__(self, "categoria", categoria)
        object.__setattr__(self, "peso_kg", peso)


class ItemCarrinho:
    """Representa um produto associado à sua quantidade no carrinho."""

    def __init__(self, produto: Produto, quantidade: int) -> None:
        if not isinstance(produto, Produto):
            raise TypeError("produto deve ser uma instância de Produto.")
        self._produto = produto
        self._quantidade = _validar_inteiro_positivo(quantidade, "quantidade")

    @property
    def produto(self) -> Produto:
        return self._produto

    @property
    def quantidade(self) -> int:
        return self._quantidade

    @quantidade.setter
    def quantidade(self, nova_quantidade: int) -> None:
        self._quantidade = _validar_inteiro_positivo(nova_quantidade, "quantidade")

    @property
    def subtotal_bruto(self) -> Decimal:
        return _arredondar_moeda(self._produto.preco_unitario * self._quantidade)

    @property
    def peso_total_kg(self) -> Decimal:
        return self._produto.peso_kg * self._quantidade

    def para_dicionario(self) -> Dict[str, Any]:
        return {
            "identificador": self._produto.identificador,
            "nome": self._produto.nome,
            "categoria": str(self._produto.categoria),
            "quantidade": self._quantidade,
            "preco_unitario": _arredondar_moeda(self._produto.preco_unitario),
            "peso_unitario_kg": self._produto.peso_kg,
            "peso_total_kg": self.peso_total_kg,
            "subtotal_bruto": self.subtotal_bruto,
        }

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ItemCarrinho):
            return NotImplemented
        return self._produto == other._produto and self._quantidade == other._quantidade

    def __repr__(self) -> str:
        return f"ItemCarrinho(produto={self._produto!r}, quantidade={self._quantidade!r})"


@dataclass(frozen=True)
class Cupom:
    """Representa um cupom de desconto percentual ou de valor fixo."""

    codigo: str
    tipo: Union[TipoDesconto, str]
    valor: ValorNumerico
    exclusivo: bool = False
    valor_minimo: Optional[ValorNumerico] = None
    categoria_elegivel: Optional[Union[CategoriaProduto, str]] = None

    def __post_init__(self) -> None:
        codigo = _validar_texto_nao_vazio(self.codigo, "codigo").upper()
        tipo = _normalizar_tipo_desconto(self.tipo)
        valor = _para_decimal(self.valor, "valor")
        if valor <= ZERO:
            raise ErroValidacao("O valor do cupom deve ser maior que zero.")
        if tipo == TipoDesconto.PERCENTUAL and valor > CEM:
            raise ErroValidacao("O desconto percentual não pode ultrapassar 100%.")
        if not isinstance(self.exclusivo, bool):
            raise TypeError("exclusivo deve ser um booleano.")

        valor_minimo: Optional[Decimal] = None
        if self.valor_minimo is not None:
            valor_minimo = _para_decimal(self.valor_minimo, "valor_minimo")
            if valor_minimo < ZERO:
                raise ErroValidacao("O valor mínimo do cupom não pode ser negativo.")
            valor_minimo = _normalizar_moeda_exata(valor_minimo)

        categoria_elegivel: Optional[Union[CategoriaProduto, str]] = None
        if self.categoria_elegivel is not None:
            categoria_elegivel = _normalizar_categoria(self.categoria_elegivel)

        object.__setattr__(self, "codigo", codigo)
        object.__setattr__(self, "tipo", tipo)
        object.__setattr__(self, "valor", _normalizar_moeda_exata(valor))
        object.__setattr__(self, "valor_minimo", valor_minimo)
        object.__setattr__(self, "categoria_elegivel", categoria_elegivel)

    @property
    def cumulativo(self) -> bool:
        return not self.exclusivo


@dataclass(frozen=True)
class DetalheDescontoCupom:
    """Detalhamento do desconto concedido por um cupom específico."""

    codigo: str
    tipo: str
    valor_configurado: Decimal
    exclusivo: bool
    categoria_elegivel: Optional[str]
    valor_minimo: Optional[Decimal]
    elegivel: bool
    desconto_calculado: Decimal
    desconto_aplicado: Decimal

    def para_dicionario(self) -> Dict[str, Any]:
        return {
            "codigo": self.codigo,
            "tipo": self.tipo,
            "valor_configurado": self.valor_configurado,
            "exclusivo": self.exclusivo,
            "categoria_elegivel": self.categoria_elegivel,
            "valor_minimo": self.valor_minimo,
            "elegivel": self.elegivel,
            "desconto_calculado": self.desconto_calculado,
            "desconto_aplicado": self.desconto_aplicado,
        }


@dataclass(frozen=True)
class ResultadoDescontos:
    """Resultado consolidado da aplicação dos cupons sobre o carrinho."""

    cupons: Tuple[DetalheDescontoCupom, ...]
    por_categoria: Dict[str, Decimal]
    total_descontos: Decimal

    def para_dicionario(self) -> Dict[str, Any]:
        return {
            "cupons": [cupom.para_dicionario() for cupom in self.cupons],
            "por_categoria": dict(self.por_categoria),
            "total": self.total_descontos,
        }


@dataclass(frozen=True)
class FaixaPeso:
    """Faixa de peso para cálculo de frete nas modalidades padrão e expressa."""

    peso_max_kg: Optional[ValorNumerico]
    valor_padrao: ValorNumerico
    valor_expressa: ValorNumerico

    def __post_init__(self) -> None:
        if self.peso_max_kg is not None:
            peso = _para_decimal(self.peso_max_kg, "peso_max_kg")
            if peso <= ZERO:
                raise ErroValidacao("peso_max_kg da faixa deve ser maior que zero.")
            object.__setattr__(self, "peso_max_kg", peso)

        padrao = _para_decimal(self.valor_padrao, "valor_padrao")
        expressa = _para_decimal(self.valor_expressa, "valor_expressa")
        if padrao < ZERO or expressa < ZERO:
            raise ErroValidacao("Os valores de frete da faixa não podem ser negativos.")

        object.__setattr__(self, "valor_padrao", _arredondar_moeda(padrao))
        object.__setattr__(self, "valor_expressa", _arredondar_moeda(expressa))


@dataclass(frozen=True)
class ResultadoFrete:
    """Resultado detalhado do cálculo de frete."""

    modalidade: str
    peso_total_kg: Decimal
    frete_gratis: bool
    valor: Decimal

    def para_dicionario(self) -> Dict[str, Any]:
        return {
            "modalidade": self.modalidade,
            "peso_total_kg": self.peso_total_kg,
            "frete_gratis": self.frete_gratis,
            "valor": self.valor,
        }


class CalculadoraFrete:
    """Calcula o frete com base em modalidade, faixas de peso e frete grátis por valor mínimo."""

    FAIXAS_PADRAO: Tuple[FaixaPeso, ...] = (
        FaixaPeso(Decimal("1.0"), Decimal("12.00"), Decimal("25.00")),
        FaixaPeso(Decimal("5.0"), Decimal("20.00"), Decimal("40.00")),
        FaixaPeso(Decimal("10.0"), Decimal("35.00"), Decimal("65.00")),
        FaixaPeso(Decimal("20.0"), Decimal("55.00"), Decimal("95.00")),
    )

    def __init__(
        self,
        faixas: Optional[Sequence[FaixaPeso]] = None,
        valor_minimo_frete_gratis: ValorNumerico = Decimal("200.00"),
        adicional_por_kg_padrao: ValorNumerico = Decimal("3.00"),
        adicional_por_kg_expressa: ValorNumerico = Decimal("6.00"),
        frete_gratis_peso_zero: bool = False,
    ) -> None:
        faixas_origem = self.FAIXAS_PADRAO if faixas is None else tuple(faixas)
        if not faixas_origem:
            raise ErroValidacao("É necessário configurar ao menos uma faixa de peso.")

        limitadas: List[FaixaPeso] = []
        ilimitadas: List[FaixaPeso] = []
        pesos_vistos = set()

        for faixa in faixas_origem:
            if not isinstance(faixa, FaixaPeso):
                raise TypeError("Todas as faixas devem ser instâncias de FaixaPeso.")
            if faixa.peso_max_kg is None:
                ilimitadas.append(faixa)
            else:
                if faixa.peso_max_kg in pesos_vistos:
                    raise ErroValidacao(
                        f"Faixa de peso duplicada para peso_max_kg={faixa.peso_max_kg}."
                    )
                pesos_vistos.add(faixa.peso_max_kg)
                limitadas.append(faixa)

        if len(ilimitadas) > 1:
            raise ErroValidacao("Só é permitida uma faixa de peso sem limite superior.")

        limitadas.sort(key=lambda faixa: faixa.peso_max_kg)  # type: ignore[arg-type, return-value]
        self._faixas: Tuple[FaixaPeso, ...] = tuple(limitadas + ilimitadas)

        minimo = _para_decimal(valor_minimo_frete_gratis, "valor_minimo_frete_gratis")
        if minimo < ZERO:
            raise ErroValidacao("O valor mínimo para frete grátis não pode ser negativo.")
        self.valor_minimo_frete_gratis = _arredondar_moeda(minimo)

        ad_padrao = _para_decimal(adicional_por_kg_padrao, "adicional_por_kg_padrao")
        ad_expressa = _para_decimal(adicional_por_kg_expressa, "adicional_por_kg_expressa")
        if ad_padrao < ZERO or ad_expressa < ZERO:
            raise ErroValidacao("Os valores adicionais por kg não podem ser negativos.")
        self.adicional_por_kg_padrao = _arredondar_moeda(ad_padrao)
        self.adicional_por_kg_expressa = _arredondar_moeda(ad_expressa)

        if not isinstance(frete_gratis_peso_zero, bool):
            raise TypeError("frete_gratis_peso_zero deve ser um booleano.")
        self.frete_gratis_peso_zero = frete_gratis_peso_zero

    @property
    def faixas(self) -> Tuple[FaixaPeso, ...]:
        return self._faixas

    def calcular(
        self,
        peso_total_kg: ValorNumerico,
        valor_liquido: ValorNumerico,
        modalidade: Union[ModalidadeFrete, str] = ModalidadeFrete.PADRAO,
        carrinho_vazio: bool = False,
    ) -> ResultadoFrete:
        """Calcula o frete considerando modalidade, peso total e valor líquido após descontos.

        Compras na modalidade padrão com valor líquido igual ou superior a
        `valor_minimo_frete_gratis` recebem frete grátis.
        """
        modalidade_norm = _normalizar_modalidade_frete(modalidade)
        peso = _para_decimal(peso_total_kg, "peso_total_kg")
        liquido = _para_decimal(valor_liquido, "valor_liquido")
        if peso < ZERO or liquido < ZERO:
            raise ErroValidacao("Peso total e valor líquido não podem ser negativos.")

        if carrinho_vazio:
            return ResultadoFrete(
                modalidade=str(modalidade_norm),
                peso_total_kg=ZERO,
                frete_gratis=False,
                valor=ZERO,
            )

        if (
            modalidade_norm == ModalidadeFrete.PADRAO
            and liquido >= self.valor_minimo_frete_gratis
        ):
            return ResultadoFrete(
                modalidade=str(modalidade_norm),
                peso_total_kg=peso,
                frete_gratis=True,
                valor=ZERO,
            )

        if self.frete_gratis_peso_zero and peso == ZERO:
            return ResultadoFrete(
                modalidade=str(modalidade_norm),
                peso_total_kg=ZERO,
                frete_gratis=True,
                valor=ZERO,
            )

        for faixa in self._faixas:
            if faixa.peso_max_kg is None or peso <= faixa.peso_max_kg:
                valor_faixa = (
                    faixa.valor_padrao
                    if modalidade_norm == ModalidadeFrete.PADRAO
                    else faixa.valor_expressa
                )
                return ResultadoFrete(
                    modalidade=str(modalidade_norm),
                    peso_total_kg=peso,
                    frete_gratis=False,
                    valor=valor_faixa,
                )

        ultima = self._faixas[-1]
        assert ultima.peso_max_kg is not None
        excesso_kg = peso - ultima.peso_max_kg
        valor_base = (
            ultima.valor_padrao
            if modalidade_norm == ModalidadeFrete.PADRAO
            else ultima.valor_expressa
        )
        adicional_kg = (
            self.adicional_por_kg_padrao
            if modalidade_norm == ModalidadeFrete.PADRAO
            else self.adicional_por_kg_expressa
        )
        valor_total = _arredondar_moeda(valor_base + excesso_kg * adicional_kg)
        return ResultadoFrete(
            modalidade=str(modalidade_norm),
            peso_total_kg=peso,
            frete_gratis=False,
            valor=valor_total,
        )


@dataclass(frozen=True)
class DetalheImpostoCategoria:
    """Detalhamento tributário de uma categoria de produtos."""

    categoria: str
    subtotal_bruto: Decimal
    desconto_proporcional: Decimal
    base_calculo: Decimal
    aliquota: Decimal
    isento: bool
    valor_imposto: Decimal

    def para_dicionario(self) -> Dict[str, Any]:
        return {
            "categoria": self.categoria,
            "subtotal_bruto": self.subtotal_bruto,
            "desconto_proporcional": self.desconto_proporcional,
            "base_calculo": self.base_calculo,
            "aliquota": self.aliquota,
            "isento": self.isento,
            "valor_imposto": self.valor_imposto,
        }


@dataclass(frozen=True)
class ResultadoImpostos:
    """Resultado consolidado do cálculo de impostos por categoria."""

    por_categoria: Dict[str, DetalheImpostoCategoria]
    total_impostos: Decimal

    def para_dicionario(self) -> Dict[str, Dict[str, Any]]:
        return {
            categoria: detalhe.para_dicionario()
            for categoria, detalhe in self.por_categoria.items()
        }


class CalculadoraImpostos:
    """Calcula impostos discriminados por categoria considerando descontos proporcionais."""

    ALIQUOTAS_PADRAO: Dict[str, Decimal] = {
        CategoriaProduto.ALIMENTOS.value: Decimal("0.07"),
        CategoriaProduto.ELETRONICOS.value: Decimal("0.18"),
        CategoriaProduto.VESTUARIO.value: Decimal("0.12"),
        CategoriaProduto.LIVROS.value: Decimal("0.00"),
    }

    def __init__(
        self,
        aliquotas: Optional[Dict[Union[CategoriaProduto, str], ValorNumerico]] = None,
        aliquota_padrao: ValorNumerico = Decimal("0.15"),
    ) -> None:
        self._aliquotas: Dict[str, Decimal] = dict(self.ALIQUOTAS_PADRAO)
        if aliquotas is not None:
            for categoria, taxa in aliquotas.items():
                chave = str(_normalizar_categoria(categoria))
                self._aliquotas[chave] = self._validar_aliquota(taxa, f"aliquota[{chave}]")

        self.aliquota_padrao = self._validar_aliquota(aliquota_padrao, "aliquota_padrao")

    @staticmethod
    def _validar_aliquota(valor: ValorNumerico, nome_campo: str) -> Decimal:
        aliquota = _para_decimal(valor, nome_campo)
        if aliquota < ZERO or aliquota > Decimal("1"):
            raise ErroValidacao(
                f"{nome_campo} deve estar entre 0 e 1 (ex.: 0.18 para 18%)."
            )
        return aliquota

    def obter_aliquota(self, categoria: Union[CategoriaProduto, str]) -> Decimal:
        chave = str(_normalizar_categoria(categoria))
        return self._aliquotas.get(chave, self.aliquota_padrao)

    def calcular(
        self,
        bruto_por_categoria: Dict[str, Decimal],
        desconto_por_categoria: Dict[str, Decimal],
    ) -> ResultadoImpostos:
        detalhes: Dict[str, DetalheImpostoCategoria] = {}
        total_impostos = ZERO

        for categoria, subtotal_bruto in bruto_por_categoria.items():
            chave = str(_normalizar_categoria(categoria))
            desconto = desconto_por_categoria.get(chave, ZERO)
            base_calculo = max(ZERO, subtotal_bruto - desconto)
            aliquota = self.obter_aliquota(chave)
            valor_imposto = _arredondar_moeda(base_calculo * aliquota)

            detalhes[chave] = DetalheImpostoCategoria(
                categoria=chave,
                subtotal_bruto=subtotal_bruto,
                desconto_proporcional=desconto,
                base_calculo=base_calculo,
                aliquota=aliquota,
                isento=(aliquota == ZERO),
                valor_imposto=valor_imposto,
            )
            total_impostos += valor_imposto

        return ResultadoImpostos(
            por_categoria=detalhes,
            total_impostos=_arredondar_moeda(total_impostos),
        )


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo completo e estruturado da compra."""

    itens: Tuple[ItemCarrinho, ...]
    subtotal_bruto: Decimal
    descontos: ResultadoDescontos
    subtotal_liquido: Decimal
    impostos: ResultadoImpostos
    frete: ResultadoFrete
    total_final: Decimal

    def para_dicionario(self) -> Dict[str, Any]:
        return {
            "itens": [item.para_dicionario() for item in self.itens],
            "subtotal_bruto": self.subtotal_bruto,
            "descontos": self.descontos.para_dicionario(),
            "subtotal_liquido": self.subtotal_liquido,
            "impostos_por_categoria": self.impostos.para_dicionario(),
            "total_impostos": self.impostos.total_impostos,
            "frete": self.frete.para_dicionario(),
            "valor_frete": self.frete.valor,
            "total_final": self.total_final,
        }


class CarrinhoCompras:
    """Gerencia itens, cupons, cálculo de frete, impostos e resumo da compra."""

    def __init__(
        self,
        modalidade_frete: Union[ModalidadeFrete, str] = ModalidadeFrete.PADRAO,
        calculadora_frete: Optional[CalculadoraFrete] = None,
        calculadora_impostos: Optional[CalculadoraImpostos] = None,
    ) -> None:
        self._itens: Dict[str, ItemCarrinho] = {}
        self._cupons: Dict[str, Cupom] = {}
        self._modalidade_frete = _normalizar_modalidade_frete(modalidade_frete)
        self._calculadora_frete = (
            calculadora_frete if calculadora_frete is not None else CalculadoraFrete()
        )
        self._calculadora_impostos = (
            calculadora_impostos
            if calculadora_impostos is not None
            else CalculadoraImpostos()
        )

    @property
    def itens(self) -> Tuple[ItemCarrinho, ...]:
        return tuple(self._itens.values())

    @property
    def cupons_aplicados(self) -> Tuple[Cupom, ...]:
        return tuple(self._cupons.values())

    @property
    def modalidade_frete(self) -> ModalidadeFrete:
        return self._modalidade_frete

    @modalidade_frete.setter
    def modalidade_frete(self, modalidade: Union[ModalidadeFrete, str]) -> None:
        self.definir_modalidade_frete(modalidade)

    @property
    def esta_vazio(self) -> bool:
        return len(self._itens) == 0

    @property
    def quantidade_total_itens(self) -> int:
        return sum(item.quantidade for item in self._itens.values())

    def _extrair_identificador(self, produto_ou_id: Union[str, Produto]) -> str:
        if isinstance(produto_ou_id, Produto):
            return produto_ou_id.identificador
        return _validar_texto_nao_vazio(produto_ou_id, "identificador_produto")

    def _subtotais_por_categoria(self) -> Dict[str, Decimal]:
        subtotais: Dict[str, Decimal] = {}
        for item in self._itens.values():
            categoria = str(item.produto.categoria)
            subtotais[categoria] = subtotais.get(categoria, ZERO) + item.subtotal_bruto
        return subtotais

    def adicionar_item(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        if not isinstance(produto, Produto):
            raise TypeError("produto deve ser uma instância de Produto.")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")

        existente = self._itens.get(produto.identificador)
        if existente is not None:
            if existente.produto != produto:
                raise ErroValidacao(
                    f"Já existe um produto distinto com identificador {produto.identificador!r}."
                )
            existente.quantidade = existente.quantidade + qtd
            return existente

        novo_item = ItemCarrinho(produto=produto, quantidade=qtd)
        self._itens[produto.identificador] = novo_item
        return novo_item

    def atualizar_quantidade(
        self, identificador_produto: Union[str, Produto], nova_quantidade: int
    ) -> ItemCarrinho:
        identificador = self._extrair_identificador(identificador_produto)
        qtd = _validar_inteiro_positivo(nova_quantidade, "nova_quantidade")

        item = self._itens.get(identificador)
        if item is None:
            raise ItemNaoEncontradoError(
                f"Produto com identificador {identificador!r} não está no carrinho."
            )
        item.quantidade = qtd
        return item

    def remover_item(self, identificador_produto: Union[str, Produto]) -> ItemCarrinho:
        identificador = self._extrair_identificador(identificador_produto)
        item = self._itens.pop(identificador, None)
        if item is None:
            raise ItemNaoEncontradoError(
                f"Produto com identificador {identificador!r} não está no carrinho."
            )
        return item

    def limpar(self) -> None:
        self._itens.clear()
        self._cupons.clear()

    def definir_modalidade_frete(self, modalidade: Union[ModalidadeFrete, str]) -> None:
        self._modalidade_frete = _normalizar_modalidade_frete(modalidade)

    def aplicar_cupom(self, cupom: Cupom) -> None:
        if not isinstance(cupom, Cupom):
            raise TypeError("cupom deve ser uma instância de Cupom.")

        if cupom.codigo in self._cupons:
            raise ErroCupom(f"O cupom {cupom.codigo!r} já foi aplicado ao carrinho.")

        for aplicado in self._cupons.values():
            if aplicado.exclusivo:
                raise ErroCupom(
                    f"O cupom exclusivo {aplicado.codigo!r} já está aplicado e não pode "
                    "ser combinado com outros cupons."
                )

        if cupom.exclusivo and self._cupons:
            raise ErroCupom(
                f"O cupom exclusivo {cupom.codigo!r} não pode ser combinado com outros cupons."
            )

        subtotal_bruto = self.calcular_subtotal_bruto()
        if cupom.valor_minimo is not None and subtotal_bruto < cupom.valor_minimo:
            raise ErroCupom(
                f"O cupom {cupom.codigo!r} exige valor mínimo de compra de "
                f"R$ {cupom.valor_minimo:.2f}."
            )

        if cupom.categoria_elegivel is not None:
            chave_categoria = str(cupom.categoria_elegivel)
            subtotal_categoria = self._subtotais_por_categoria().get(chave_categoria, ZERO)
            if subtotal_categoria <= ZERO:
                raise ErroCupom(
                    f"O cupom {cupom.codigo!r} exige itens da categoria {chave_categoria!r}."
                )

        self._cupons[cupom.codigo] = cupom

    def remover_cupom(self, codigo: str) -> Cupom:
        codigo_norm = _validar_texto_nao_vazio(codigo, "codigo").upper()
        cupom = self._cupons.pop(codigo_norm, None)
        if cupom is None:
            raise ErroCupom(f"O cupom {codigo_norm!r} não está aplicado ao carrinho.")
        return cupom

    def calcular_subtotal_bruto(self) -> Decimal:
        return _arredondar_moeda(
            sum((item.subtotal_bruto for item in self._itens.values()), ZERO)
        )

    def calcular_peso_total(self) -> Decimal:
        return sum((item.peso_total_kg for item in self._itens.values()), ZERO)

    def _avaliar_elegibilidade_cupom(
        self,
        cupom: Cupom,
        subtotal_bruto: Decimal,
        bruto_por_categoria: Dict[str, Decimal],
    ) -> Tuple[bool, Decimal]:
        atende_minimo = cupom.valor_minimo is None or subtotal_bruto >= cupom.valor_minimo
        if cupom.categoria_elegivel is not None:
            base = bruto_por_categoria.get(str(cupom.categoria_elegivel), ZERO)
            return atende_minimo and base > ZERO, base
        return atende_minimo and subtotal_bruto > ZERO, subtotal_bruto

    def calcular_descontos(self) -> ResultadoDescontos:
        bruto_por_categoria = self._subtotais_por_categoria()
        subtotal_bruto = sum(bruto_por_categoria.values(), ZERO)
        saldo_por_categoria = dict(bruto_por_categoria)
        desconto_por_categoria = {cat: ZERO for cat in bruto_por_categoria}

        detalhes_por_codigo: Dict[str, DetalheDescontoCupom] = {}

        # Cupons restritos a categoria são processados antes dos gerais para evitar
        # que descontos globais consumam antecipadamente o saldo específico elegível.
        cupons_categoria = [
            cupom for cupom in self._cupons.values() if cupom.categoria_elegivel is not None
        ]
        cupons_gerais = [
            cupom for cupom in self._cupons.values() if cupom.categoria_elegivel is None
        ]

        for cupom in cupons_categoria:
            assert cupom.categoria_elegivel is not None
            chave_cat = str(cupom.categoria_elegivel)
            elegivel, base = self._avaliar_elegibilidade_cupom(
                cupom, subtotal_bruto, bruto_por_categoria
            )
            if not elegivel:
                desconto_calculado = ZERO
                desconto_aplicado = ZERO
            else:
                if cupom.tipo == TipoDesconto.PERCENTUAL:
                    desconto_calculado = _arredondar_moeda(base * (cupom.valor / CEM))
                else:
                    desconto_calculado = _arredondar_moeda(cupom.valor)

                saldo_cat = saldo_por_categoria.get(chave_cat, ZERO)
                desconto_aplicado = min(desconto_calculado, saldo_cat)
                saldo_por_categoria[chave_cat] = saldo_cat - desconto_aplicado
                desconto_por_categoria[chave_cat] += desconto_aplicado

            detalhes_por_codigo[cupom.codigo] = DetalheDescontoCupom(
                codigo=cupom.codigo,
                tipo=str(cupom.tipo),
                valor_configurado=cupom.valor,
                exclusivo=cupom.exclusivo,
                categoria_elegivel=chave_cat,
                valor_minimo=cupom.valor_minimo,
                elegivel=elegivel,
                desconto_calculado=desconto_calculado,
                desconto_aplicado=desconto_aplicado,
            )

        for cupom in cupons_gerais:
            elegivel, _ = self._avaliar_elegibilidade_cupom(
                cupom, subtotal_bruto, bruto_por_categoria
            )
            if not elegivel:
                desconto_calculado = ZERO
                desconto_aplicado = ZERO
            else:
                saldo_total = sum(saldo_por_categoria.values(), ZERO)
                if cupom.tipo == TipoDesconto.PERCENTUAL:
                    fator = cupom.valor / CEM
                    desconto_calculado = _arredondar_moeda(subtotal_bruto * fator)
                    desejado_por_cat = {
                        cat: min(saldo_por_categoria[cat], bruto_por_categoria[cat] * fator)
                        for cat in bruto_por_categoria
                    }
                    alvo = min(_arredondar_moeda(sum(desejado_por_cat.values(), ZERO)), saldo_total)
                    alocacao = _distribuir_proporcionalmente(
                        alvo, desejado_por_cat, saldo_por_categoria
                    )
                else:
                    desconto_calculado = _arredondar_moeda(cupom.valor)
                    alvo = min(desconto_calculado, saldo_total)
                    alocacao = _distribuir_proporcionalmente(
                        alvo, saldo_por_categoria, saldo_por_categoria
                    )

                desconto_aplicado = sum(alocacao.values(), ZERO)
                for cat, valor_desc in alocacao.items():
                    saldo_por_categoria[cat] -= valor_desc
                    desconto_por_categoria[cat] += valor_desc

            detalhes_por_codigo[cupom.codigo] = DetalheDescontoCupom(
                codigo=cupom.codigo,
                tipo=str(cupom.tipo),
                valor_configurado=cupom.valor,
                exclusivo=cupom.exclusivo,
                categoria_elegivel=None,
                valor_minimo=cupom.valor_minimo,
                elegivel=elegivel,
                desconto_calculado=desconto_calculado,
                desconto_aplicado=desconto_aplicado,
            )

        detalhes_ordenados = tuple(
            detalhes_por_codigo[codigo] for codigo in self._cupons
        )
        total_descontos = _arredondar_moeda(sum(desconto_por_categoria.values(), ZERO))
        return ResultadoDescontos(
            cupons=detalhes_ordenados,
            por_categoria=desconto_por_categoria,
            total_descontos=total_descontos,
        )

    def calcular_subtotal_liquido(self) -> Decimal:
        subtotal_bruto = self.calcular_subtotal_bruto()
        descontos = self.calcular_descontos()
        return max(ZERO, _arredondar_moeda(subtotal_bruto - descontos.total_descontos))

    def calcular_impostos(self) -> ResultadoImpostos:
        bruto_por_categoria = self._subtotais_por_categoria()
        descontos = self.calcular_descontos()
        return self._calculadora_impostos.calcular(
            bruto_por_categoria=bruto_por_categoria,
            desconto_por_categoria=descontos.por_categoria,
        )

    def calcular_frete(self) -> ResultadoFrete:
        return self._calculadora_frete.calcular(
            peso_total_kg=self.calcular_peso_total(),
            valor_liquido=self.calcular_subtotal_liquido(),
            modalidade=self._modalidade_frete,
            carrinho_vazio=self.esta_vazio,
        )

    def calcular_total(self) -> Decimal:
        return self.obter_resumo().total_final

    def obter_resumo(self) -> ResumoCompra:
        subtotal_bruto = self.calcular_subtotal_bruto()
        descontos = self.calcular_descontos()
        subtotal_liquido = max(ZERO, _arredondar_moeda(subtotal_bruto - descontos.total_descontos))
        impostos = self._calculadora_impostos.calcular(
            bruto_por_categoria=self._subtotais_por_categoria(),
            desconto_por_categoria=descontos.por_categoria,
        )
        frete = self._calculadora_frete.calcular(
            peso_total_kg=self.calcular_peso_total(),
            valor_liquido=subtotal_liquido,
            modalidade=self._modalidade_frete,
            carrinho_vazio=self.esta_vazio,
        )
        total_final = _arredondar_moeda(
            subtotal_liquido + impostos.total_impostos + frete.valor
        )
        return ResumoCompra(
            itens=self.itens,
            subtotal_bruto=subtotal_bruto,
            descontos=descontos,
            subtotal_liquido=subtotal_liquido,
            impostos=impostos,
            frete=frete,
            total_final=total_final,
        )

    def gerar_resumo(self) -> Dict[str, Any]:
        return self.obter_resumo().para_dicionario()


if __name__ == "__main__":
    from pprint import pprint

    carrinho = CarrinhoCompras(modalidade_frete=ModalidadeFrete.PADRAO)

    livro = Produto("LIV-01", "Arquitetura Limpa", "120.00", CategoriaProduto.LIVROS, "0.6")
    fone = Produto("ELE-01", "Fone Bluetooth", "350.00", CategoriaProduto.ELETRONICOS, "0.4")
    camisa = Produto("VES-01", "Camisa Social", "150.00", CategoriaProduto.VESTUARIO, "0.3")
    cafe = Produto("ALI-01", "Café Especial 1kg", "60.00", CategoriaProduto.ALIMENTOS, "1.0")

    carrinho.adicionar_item(livro, 2)
    carrinho.adicionar_item(fone, 1)
    carrinho.adicionar_item(camisa, 1)
    carrinho.adicionar_item(cafe, 2)
    carrinho.atualizar_quantidade("ALI-01", 1)
    carrinho.remover_item("VES-01")

    cupom_livros = Cupom(
        codigo="LEIA10",
        tipo=TipoDesconto.PERCENTUAL,
        valor=10,
        exclusivo=False,
        categoria_elegivel=CategoriaProduto.LIVROS,
    )
    cupom_geral = Cupom(
        codigo="BEMVINDO50",
        tipo=TipoDesconto.VALOR_FIXO,
        valor=50,
        exclusivo=False,
        valor_minimo=200,
    )

    carrinho.aplicar_cupom(cupom_livros)
    carrinho.aplicar_cupom(cupom_geral)

    pprint(carrinho.gerar_resumo(), sort_dicts=False)
