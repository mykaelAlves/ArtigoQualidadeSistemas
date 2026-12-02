from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Any, Mapping, Sequence


DUAS_CASAS = Decimal("0.01")
CEM = Decimal("100")
ZERO = Decimal("0.00")


class ErroCarrinho(Exception):
    """Exceção base para erros de regra de negócio no carrinho de compras."""


class ErroValidacao(ErroCarrinho, ValueError):
    """Lançada quando dados ou parâmetros inválidos são fornecidos."""


class ErroCupom(ErroCarrinho, ValueError):
    """Lançada quando há violação nas regras de aplicação ou combinação de cupons."""


class ErroItemNaoEncontrado(ErroCarrinho, KeyError):
    """Lançada quando um item esperado não é encontrado no carrinho."""

    def __str__(self) -> str:
        return Exception.__str__(self)


class CategoriaProduto(str, Enum):
    """Categorias padrão suportadas pelo sistema."""

    ALIMENTOS = "alimentos"
    ELETRONICOS = "eletronicos"
    VESTUARIO = "vestuario"
    LIVROS = "livros"

    def __str__(self) -> str:
        return self.value


class TipoDesconto(str, Enum):
    """Tipos de desconto suportados por um cupom."""

    PERCENTUAL = "percentual"
    VALOR_FIXO = "valor_fixo"

    def __str__(self) -> str:
        return self.value


class ModoCupom(str, Enum):
    """Define se o cupom pode ou não ser combinado com outros cupons."""

    EXCLUSIVO = "exclusivo"
    CUMULATIVO = "cumulativo"

    def __str__(self) -> str:
        return self.value


class ModalidadeFrete(str, Enum):
    """Modalidades de entrega disponíveis."""

    PADRAO = "padrao"
    EXPRESSA = "expressa"

    def __str__(self) -> str:
        return self.value


ValorNumerico = Decimal | int | float | str


def _para_decimal(valor: ValorNumerico, nome_campo: str) -> Decimal:
    if isinstance(valor, bool):
        raise ErroValidacao(f"'{nome_campo}' deve ser numérico, não booleano.")
    try:
        if isinstance(valor, Decimal):
            resultado = valor
        elif isinstance(valor, float):
            resultado = Decimal(str(valor))
        elif isinstance(valor, (int, str)):
            resultado = Decimal(valor)
        else:
            raise ErroValidacao(
                f"'{nome_campo}' deve ser Decimal, int, float ou str numérica."
            )
    except InvalidOperation as exc:
        raise ErroValidacao(f"'{nome_campo}' possui formato numérico inválido: {valor!r}.") from exc

    if not resultado.is_finite():
        raise ErroValidacao(f"'{nome_campo}' deve ser um número finito.")
    return resultado


def _arredondar_moeda(valor: Decimal) -> Decimal:
    return valor.quantize(DUAS_CASAS, rounding=ROUND_HALF_UP)


def _validar_texto_nao_vazio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str):
        raise ErroValidacao(f"'{nome_campo}' deve ser uma string.")
    texto = valor.strip()
    if not texto:
        raise ErroValidacao(f"'{nome_campo}' não pode ser vazio.")
    return texto


def _validar_inteiro_positivo(valor: int, nome_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErroValidacao(f"'{nome_campo}' deve ser um número inteiro.")
    if valor <= 0:
        raise ErroValidacao(f"'{nome_campo}' deve ser um inteiro positivo (> 0).")
    return valor


def _normalizar_categoria(categoria: CategoriaProduto | str) -> CategoriaProduto | str:
    if isinstance(categoria, CategoriaProduto):
        return categoria
    texto = _validar_texto_nao_vazio(categoria, "categoria").lower()
    try:
        return CategoriaProduto(texto)
    except ValueError:
        return texto


def _chave_categoria(categoria: CategoriaProduto | str) -> str:
    if isinstance(categoria, CategoriaProduto):
        return categoria.value
    return _validar_texto_nao_vazio(categoria, "categoria").lower()


def _normalizar_enum(
    valor: Any,
    classe_enum: type[Enum],
    nome_campo: str,
) -> Any:
    if isinstance(valor, classe_enum):
        return valor
    if isinstance(valor, str):
        texto = valor.strip().lower()
        try:
            return classe_enum(texto)
        except ValueError as exc:
            opcoes = ", ".join(m.value for m in classe_enum)
            raise ErroValidacao(
                f"'{nome_campo}' inválido: {valor!r}. Opções válidas: {opcoes}."
            ) from exc
    opcoes = ", ".join(m.value for m in classe_enum)
    raise ErroValidacao(f"'{nome_campo}' inválido: {valor!r}. Opções válidas: {opcoes}.")


def _distribuir_proporcionalmente(
    total: Decimal,
    pesos: Mapping[str, Decimal],
) -> dict[str, Decimal]:
    """Distribui um valor monetário proporcionalmente aos pesos usando Maior Resto."""
    resultado: dict[str, Decimal] = {chave: ZERO for chave in pesos}
    total_arredondado = _arredondar_moeda(total)
    if total_arredondado <= ZERO:
        return resultado

    soma_pesos = sum((peso for peso in pesos.values() if peso > ZERO), Decimal("0"))
    if soma_pesos <= ZERO:
        return resultado

    total_centavos = int((total_arredondado * CEM).to_integral_value(rounding=ROUND_HALF_UP))
    centavos_base: dict[str, int] = {}
    restos: list[tuple[Decimal, str]] = []

    for chave, peso in pesos.items():
        if peso <= ZERO:
            centavos_base[chave] = 0
            continue
        quota_exata = (Decimal(total_centavos) * peso) / soma_pesos
        base = int(quota_exata)
        limite_chave = int((_arredondar_moeda(peso) * CEM).to_integral_value(rounding=ROUND_HALF_UP))
        if base > limite_chave:
            base = limite_chave
        centavos_base[chave] = base
        if base < limite_chave:
            restos.append((quota_exata - base, chave))

    faltam = total_centavos - sum(centavos_base.values())
    restos.sort(key=lambda item: (-item[0], item[1]))

    for _, chave in restos:
        if faltam <= 0:
            break
        centavos_base[chave] += 1
        faltam -= 1

    for chave, centavos in centavos_base.items():
        resultado[chave] = _arredondar_moeda(Decimal(centavos) / CEM)
    return resultado


@dataclass(frozen=True)
class Produto:
    """Representa um produto comercializável no sistema."""

    id: str
    nome: str
    preco_unitario: ValorNumerico
    categoria: CategoriaProduto | str
    peso_kg: ValorNumerico

    def __post_init__(self) -> None:
        id_limpo = _validar_texto_nao_vazio(self.id, "id")
        nome_limpo = _validar_texto_nao_vazio(self.nome, "nome")
        preco = _para_decimal(self.preco_unitario, "preco_unitario")
        peso = _para_decimal(self.peso_kg, "peso_kg")
        categoria_norm = _normalizar_categoria(self.categoria)

        if preco < Decimal("0"):
            raise ErroValidacao("'preco_unitario' não pode ser negativo.")
        if peso < Decimal("0"):
            raise ErroValidacao("'peso_kg' não pode ser negativo.")

        object.__setattr__(self, "id", id_limpo)
        object.__setattr__(self, "nome", nome_limpo)
        object.__setattr__(self, "preco_unitario", preco)
        object.__setattr__(self, "categoria", categoria_norm)
        object.__setattr__(self, "peso_kg", peso)


@dataclass(frozen=True)
class ItemCarrinho:
    """Representa um item adicionado ao carrinho com sua quantidade."""

    produto: Produto
    quantidade: int

    def __post_init__(self) -> None:
        if not isinstance(self.produto, Produto):
            raise ErroValidacao("'produto' deve ser uma instância de Produto.")
        qtd = _validar_inteiro_positivo(self.quantidade, "quantidade")
        object.__setattr__(self, "quantidade", qtd)

    @property
    def subtotal_bruto(self) -> Decimal:
        """Retorna o subtotal bruto do item (preço unitário x quantidade)."""
        return _arredondar_moeda(self.produto.preco_unitario * self.quantidade)

    @property
    def peso_total_kg(self) -> Decimal:
        """Retorna o peso total em quilogramas do item no carrinho."""
        return self.produto.peso_kg * self.quantidade


@dataclass(frozen=True)
class Cupom:
    """Representa um cupom de desconto percentual ou de valor fixo."""

    codigo: str
    tipo: TipoDesconto | str
    valor: ValorNumerico
    modo: ModoCupom | str = ModoCupom.EXCLUSIVO
    valor_minimo: ValorNumerico | None = None
    categoria_elegivel: CategoriaProduto | str | None = None

    def __post_init__(self) -> None:
        codigo_limpo = _validar_texto_nao_vazio(self.codigo, "codigo").upper()
        tipo_norm = _normalizar_enum(self.tipo, TipoDesconto, "tipo")
        modo_norm = _normalizar_enum(self.modo, ModoCupom, "modo")
        valor_dec = _para_decimal(self.valor, "valor")

        if valor_dec <= Decimal("0"):
            raise ErroValidacao("'valor' do cupom deve ser maior que zero.")
        if tipo_norm == TipoDesconto.PERCENTUAL and valor_dec > CEM:
            raise ErroValidacao("Cupom percentual não pode ter valor superior a 100.")

        if self.valor_minimo is not None:
            minimo_dec = _para_decimal(self.valor_minimo, "valor_minimo")
            if minimo_dec < Decimal("0"):
                raise ErroValidacao("'valor_minimo' do cupom não pode ser negativo.")
        else:
            minimo_dec = None

        categoria_norm = (
            _normalizar_categoria(self.categoria_elegivel)
            if self.categoria_elegivel is not None
            else None
        )

        object.__setattr__(self, "codigo", codigo_limpo)
        object.__setattr__(self, "tipo", tipo_norm)
        object.__setattr__(self, "valor", valor_dec)
        object.__setattr__(self, "modo", modo_norm)
        object.__setattr__(self, "valor_minimo", minimo_dec)
        object.__setattr__(self, "categoria_elegivel", categoria_norm)

    @property
    def exclusivo(self) -> bool:
        """Indica se o cupom é exclusivo (não combinável com outros)."""
        return self.modo == ModoCupom.EXCLUSIVO

    @property
    def cumulativo(self) -> bool:
        """Indica se o cupom é cumulativo (combinável com outros cumulativos)."""
        return self.modo == ModoCupom.CUMULATIVO

    def calcular_desconto_nominal(self, base_bruta: Decimal) -> Decimal:
        """Calcula o valor nominal do desconto antes de eventuais limitadores."""
        if base_bruta <= ZERO:
            return ZERO
        if self.tipo == TipoDesconto.PERCENTUAL:
            bruto = (base_bruta * self.valor) / CEM
            return _arredondar_moeda(min(bruto, base_bruta))
        return _arredondar_moeda(min(self.valor, base_bruta))


@dataclass(frozen=True)
class FaixaPesoFrete:
    """Define uma faixa de peso (em kg) para cálculo de frete.

    Quando `peso_maximo_kg` for `None`, a faixa atua como faixa aberta superior,
    podendo aplicar `valor_kg_excedente` sobre o peso acima da faixa anterior.
    """

    peso_maximo_kg: ValorNumerico | None
    valor: ValorNumerico
    valor_kg_excedente: ValorNumerico = ZERO

    def __post_init__(self) -> None:
        if self.peso_maximo_kg is not None:
            limite = _para_decimal(self.peso_maximo_kg, "peso_maximo_kg")
            if limite <= Decimal("0"):
                raise ErroValidacao("'peso_maximo_kg' deve ser maior que zero.")
        else:
            limite = None

        valor_dec = _arredondar_moeda(_para_decimal(self.valor, "valor"))
        if valor_dec < ZERO:
            raise ErroValidacao("'valor' da faixa de frete não pode ser negativo.")

        excedente_dec = _para_decimal(self.valor_kg_excedente, "valor_kg_excedente")
        if excedente_dec < Decimal("0"):
            raise ErroValidacao("'valor_kg_excedente' não pode ser negativo.")

        object.__setattr__(self, "peso_maximo_kg", limite)
        object.__setattr__(self, "valor", valor_dec)
        object.__setattr__(self, "valor_kg_excedente", excedente_dec)


class CalculadoraFrete:
    """Calcula o frete com base em faixas de peso, modalidade e valor líquido."""

    FAIXAS_PADRAO_DEFAULT: tuple[FaixaPesoFrete, ...] = (
        FaixaPesoFrete(Decimal("1"), Decimal("12.00")),
        FaixaPesoFrete(Decimal("5"), Decimal("20.00")),
        FaixaPesoFrete(Decimal("10"), Decimal("32.00")),
        FaixaPesoFrete(Decimal("20"), Decimal("48.00")),
        FaixaPesoFrete(None, Decimal("48.00"), Decimal("2.50")),
    )

    FAIXAS_EXPRESSA_DEFAULT: tuple[FaixaPesoFrete, ...] = (
        FaixaPesoFrete(Decimal("1"), Decimal("25.00")),
        FaixaPesoFrete(Decimal("5"), Decimal("40.00")),
        FaixaPesoFrete(Decimal("10"), Decimal("62.00")),
        FaixaPesoFrete(Decimal("20"), Decimal("90.00")),
        FaixaPesoFrete(None, Decimal("90.00"), Decimal("4.50")),
    )

    def __init__(
        self,
        valor_minimo_frete_gratis: ValorNumerico = Decimal("200.00"),
        faixas_padrao: Sequence[FaixaPesoFrete] | None = None,
        faixas_expressa: Sequence[FaixaPesoFrete] | None = None,
        frete_gratis_peso_zero: bool = True,
    ) -> None:
        minimo = _arredondar_moeda(
            _para_decimal(valor_minimo_frete_gratis, "valor_minimo_frete_gratis")
        )
        if minimo < ZERO:
            raise ErroValidacao("'valor_minimo_frete_gratis' não pode ser negativo.")

        self.valor_minimo_frete_gratis = minimo
        self.frete_gratis_peso_zero = bool(frete_gratis_peso_zero)
        self._faixas: dict[ModalidadeFrete, tuple[FaixaPesoFrete, ...]] = {
            ModalidadeFrete.PADRAO: self._validar_e_ordenar_faixas(
                faixas_padrao if faixas_padrao is not None else self.FAIXAS_PADRAO_DEFAULT,
                ModalidadeFrete.PADRAO,
            ),
            ModalidadeFrete.EXPRESSA: self._validar_e_ordenar_faixas(
                faixas_expressa if faixas_expressa is not None else self.FAIXAS_EXPRESSA_DEFAULT,
                ModalidadeFrete.EXPRESSA,
            ),
        }

    @staticmethod
    def _validar_e_ordenar_faixas(
        faixas: Sequence[FaixaPesoFrete],
        modalidade: ModalidadeFrete,
    ) -> tuple[FaixaPesoFrete, ...]:
        if not faixas:
            raise ErroValidacao(f"É necessário configurar ao menos uma faixa de peso para '{modalidade.value}'.")

        faixas_limitadas: list[FaixaPesoFrete] = []
        faixas_abertas: list[FaixaPesoFrete] = []
        limites_vistos: set[Decimal] = set()

        for faixa in faixas:
            if not isinstance(faixa, FaixaPesoFrete):
                raise ErroValidacao("Todas as faixas devem ser instâncias de FaixaPesoFrete.")
            if faixa.peso_maximo_kg is None:
                faixas_abertas.append(faixa)
            else:
                if faixa.peso_maximo_kg in limites_vistos:
                    raise ErroValidacao(
                        f"Limite de peso duplicado ({faixa.peso_maximo_kg} kg) na modalidade '{modalidade.value}'."
                    )
                limites_vistos.add(faixa.peso_maximo_kg)
                faixas_limitadas.append(faixa)

        if len(faixas_abertas) > 1:
            raise ErroValidacao(
                f"Só é permitida uma faixa aberta (peso_maximo_kg=None) para '{modalidade.value}'."
            )

        faixas_limitadas.sort(key=lambda f: f.peso_maximo_kg)  # type: ignore[arg-type, return-value]
        return tuple([*faixas_limitadas, *faixas_abertas])

    def calcular(
        self,
        peso_total_kg: ValorNumerico,
        valor_liquido: ValorNumerico,
        modalidade: ModalidadeFrete | str = ModalidadeFrete.PADRAO,
        possui_itens: bool = True,
    ) -> tuple[Decimal, bool]:
        """Retorna `(valor_frete, frete_gratis)` para os parâmetros informados."""
        peso = _para_decimal(peso_total_kg, "peso_total_kg")
        liquido = _arredondar_moeda(_para_decimal(valor_liquido, "valor_liquido"))
        modalidade_norm = _normalizar_enum(modalidade, ModalidadeFrete, "modalidade")

        if peso < Decimal("0"):
            raise ErroValidacao("'peso_total_kg' não pode ser negativo.")
        if liquido < ZERO:
            raise ErroValidacao("'valor_liquido' não pode ser negativo.")

        if not possui_itens:
            return ZERO, False

        if modalidade_norm == ModalidadeFrete.PADRAO and liquido >= self.valor_minimo_frete_gratis:
            return ZERO, True

        if peso == Decimal("0") and self.frete_gratis_peso_zero:
            return ZERO, False

        limite_anterior = Decimal("0")
        for faixa in self._faixas[modalidade_norm]:
            if faixa.peso_maximo_kg is None or peso <= faixa.peso_maximo_kg:
                excedente = max(Decimal("0"), peso - limite_anterior)
                valor = faixa.valor + (excedente * faixa.valor_kg_excedente)
                return _arredondar_moeda(valor), False
            limite_anterior = faixa.peso_maximo_kg

        raise ErroValidacao(
            f"Peso total ({peso} kg) excede a faixa máxima configurada para frete '{modalidade_norm.value}'."
        )


@dataclass(frozen=True)
class ResumoItem:
    """Representação estruturada de um item no resumo da compra."""

    produto_id: str
    nome: str
    categoria: str
    quantidade: int
    preco_unitario: Decimal
    peso_unitario_kg: Decimal
    peso_total_kg: Decimal
    subtotal_bruto: Decimal

    def para_dict(self) -> dict[str, Any]:
        return {
            "produto_id": self.produto_id,
            "nome": self.nome,
            "categoria": self.categoria,
            "quantidade": self.quantidade,
            "preco_unitario": self.preco_unitario,
            "peso_unitario_kg": self.peso_unitario_kg,
            "peso_total_kg": self.peso_total_kg,
            "subtotal_bruto": self.subtotal_bruto,
        }


@dataclass(frozen=True)
class ResumoDescontoCupom:
    """Representação estruturada do desconto aplicado por um cupom."""

    codigo: str
    tipo: TipoDesconto
    modo: ModoCupom
    valor_configurado: Decimal
    categoria_elegivel: str | None
    valor_desconto: Decimal

    def para_dict(self) -> dict[str, Any]:
        return {
            "codigo": self.codigo,
            "tipo": self.tipo.value,
            "modo": self.modo.value,
            "valor_configurado": self.valor_configurado,
            "categoria_elegivel": self.categoria_elegivel,
            "valor_desconto": self.valor_desconto,
        }


@dataclass(frozen=True)
class ResumoImpostoCategoria:
    """Representação estruturada do imposto calculado para uma categoria."""

    categoria: str
    subtotal_bruto: Decimal
    desconto_proporcional: Decimal
    base_calculo: Decimal
    aliquota_percentual: Decimal
    isento: bool
    valor_imposto: Decimal

    def para_dict(self) -> dict[str, Any]:
        return {
            "categoria": self.categoria,
            "subtotal_bruto": self.subtotal_bruto,
            "desconto_proporcional": self.desconto_proporcional,
            "base_calculo": self.base_calculo,
            "aliquota_percentual": self.aliquota_percentual,
            "isento": self.isento,
            "valor_imposto": self.valor_imposto,
        }


@dataclass(frozen=True)
class ResumoCompra:
    """Resumo consolidado do carrinho de compras."""

    itens: tuple[ResumoItem, ...]
    subtotal_bruto: Decimal
    descontos_discriminados: tuple[ResumoDescontoCupom, ...]
    desconto_total: Decimal
    subtotal_liquido: Decimal
    impostos_por_categoria: dict[str, ResumoImpostoCategoria]
    imposto_total: Decimal
    modalidade_frete: ModalidadeFrete
    peso_total_kg: Decimal
    valor_frete: Decimal
    frete_gratis: bool
    total_final: Decimal

    def para_dict(self) -> dict[str, Any]:
        return {
            "itens": [item.para_dict() for item in self.itens],
            "subtotal_bruto": self.subtotal_bruto,
            "descontos_discriminados": [d.para_dict() for d in self.descontos_discriminados],
            "desconto_total": self.desconto_total,
            "subtotal_liquido": self.subtotal_liquido,
            "impostos_por_categoria": {
                cat: imp.para_dict() for cat, imp in self.impostos_por_categoria.items()
            },
            "imposto_total": self.imposto_total,
            "modalidade_frete": self.modalidade_frete.value,
            "peso_total_kg": self.peso_total_kg,
            "valor_frete": self.valor_frete,
            "frete_gratis": self.frete_gratis,
            "total_final": self.total_final,
        }


class CalculadoraImpostos:
    """Calcula impostos discriminados por categoria considerando descontos proporcionais."""

    ALIQUOTAS_PADRAO: dict[str, Decimal] = {
        CategoriaProduto.LIVROS.value: Decimal("0.00"),
        CategoriaProduto.ALIMENTOS.value: Decimal("7.00"),
        CategoriaProduto.VESTUARIO.value: Decimal("12.00"),
        CategoriaProduto.ELETRONICOS.value: Decimal("18.00"),
    }

    def __init__(
        self,
        aliquotas_por_categoria: Mapping[CategoriaProduto | str, ValorNumerico] | None = None,
        aliquota_padrao: ValorNumerico = Decimal("10.00"),
    ) -> None:
        padrao = _para_decimal(aliquota_padrao, "aliquota_padrao")
        self._validar_aliquota(padrao, "aliquota_padrao")
        self.aliquota_padrao = padrao

        self._aliquotas: dict[str, Decimal] = dict(self.ALIQUOTAS_PADRAO)
        if aliquotas_por_categoria is not None:
            for categoria, aliquota in aliquotas_por_categoria.items():
                self.definir_aliquota(categoria, aliquota)

    @staticmethod
    def _validar_aliquota(aliquota: Decimal, referencia: str) -> None:
        if aliquota < Decimal("0") or aliquota > CEM:
            raise ErroValidacao(f"Alíquota '{referencia}' deve estar entre 0 e 100 (%).")

    def definir_aliquota(
        self,
        categoria: CategoriaProduto | str,
        aliquota_percentual: ValorNumerico,
    ) -> None:
        """Define ou atualiza a alíquota percentual (0 a 100) para uma categoria."""
        chave = _chave_categoria(categoria)
        aliquota = _para_decimal(aliquota_percentual, f"aliquota[{chave}]")
        self._validar_aliquota(aliquota, chave)
        self._aliquotas[chave] = aliquota

    def obter_aliquota(self, categoria: CategoriaProduto | str) -> Decimal:
        """Retorna a alíquota percentual aplicável à categoria."""
        chave = _chave_categoria(categoria)
        return self._aliquotas.get(chave, self.aliquota_padrao)

    def calcular(
        self,
        subtotais_por_categoria: Mapping[str, Decimal],
        descontos_por_categoria: Mapping[str, Decimal],
    ) -> dict[str, ResumoImpostoCategoria]:
        """Calcula impostos discriminados por categoria sobre o valor líquido tributável."""
        impostos: dict[str, ResumoImpostoCategoria] = {}
        for categoria, subtotal_bruto in subtotais_por_categoria.items():
            chave = _chave_categoria(categoria)
            bruto = _arredondar_moeda(subtotal_bruto)
            desconto = _arredondar_moeda(descontos_por_categoria.get(chave, ZERO))
            if desconto > bruto:
                desconto = bruto
            base_calculo = _arredondar_moeda(bruto - desconto)
            aliquota = self.obter_aliquota(chave)
            isento = aliquota == Decimal("0")
            valor_imposto = (
                ZERO if isento else _arredondar_moeda((base_calculo * aliquota) / CEM)
            )
            impostos[chave] = ResumoImpostoCategoria(
                categoria=chave,
                subtotal_bruto=bruto,
                desconto_proporcional=desconto,
                base_calculo=base_calculo,
                aliquota_percentual=aliquota,
                isento=isento,
                valor_imposto=valor_imposto,
            )
        return impostos


class CarrinhoCompras:
    """Gerencia itens, cupons, frete, impostos e resumo de uma compra."""

    def __init__(
        self,
        calculadora_frete: CalculadoraFrete | None = None,
        calculadora_impostos: CalculadoraImpostos | None = None,
        modalidade_frete: ModalidadeFrete | str = ModalidadeFrete.PADRAO,
    ) -> None:
        self._itens: dict[str, ItemCarrinho] = {}
        self._cupons: list[Cupom] = []
        self._calculadora_frete = (
            calculadora_frete if calculadora_frete is not None else CalculadoraFrete()
        )
        self._calculadora_impostos = (
            calculadora_impostos if calculadora_impostos is not None else CalculadoraImpostos()
        )
        self._modalidade_frete: ModalidadeFrete = _normalizar_enum(
            modalidade_frete, ModalidadeFrete, "modalidade_frete"
        )

    @property
    def itens(self) -> tuple[ItemCarrinho, ...]:
        """Retorna uma cópia imutável dos itens atualmente no carrinho."""
        return tuple(self._itens.values())

    @property
    def cupons_aplicados(self) -> tuple[Cupom, ...]:
        """Retorna os cupons atualmente aplicados ao carrinho."""
        return tuple(self._cupons)

    @property
    def modalidade_frete(self) -> ModalidadeFrete:
        """Retorna a modalidade de frete configurada no carrinho."""
        return self._modalidade_frete

    def definir_modalidade_frete(self, modalidade: ModalidadeFrete | str) -> None:
        """Altera a modalidade de frete selecionada no carrinho."""
        self._modalidade_frete = _normalizar_enum(modalidade, ModalidadeFrete, "modalidade")

    def adicionar_produto(self, produto: Produto, quantidade: int = 1) -> ItemCarrinho:
        """Adiciona um produto ao carrinho ou incrementa sua quantidade se já existir."""
        if not isinstance(produto, Produto):
            raise ErroValidacao("'produto' deve ser uma instância de Produto.")
        qtd = _validar_inteiro_positivo(quantidade, "quantidade")

        existente = self._itens.get(produto.id)
        if existente is not None:
            if existente.produto != produto:
                raise ErroValidacao(
                    f"Já existe um produto distinto cadastrado com o id '{produto.id}'."
                )
            novo_item = ItemCarrinho(
                produto=existente.produto,
                quantidade=existente.quantidade + qtd,
            )
        else:
            novo_item = ItemCarrinho(produto=produto, quantidade=qtd)

        self._itens[produto.id] = novo_item
        return novo_item

    def atualizar_quantidade(self, produto_id: str, nova_quantidade: int) -> ItemCarrinho:
        """Atualiza a quantidade de um produto já presente no carrinho."""
        id_limpo = _validar_texto_nao_vazio(produto_id, "produto_id")
        if id_limpo not in self._itens:
            raise ErroItemNaoEncontrado(f"Produto '{id_limpo}' não encontrado no carrinho.")

        qtd = _validar_inteiro_positivo(nova_quantidade, "nova_quantidade")
        item_atualizado = ItemCarrinho(produto=self._itens[id_limpo].produto, quantidade=qtd)
        self._itens[id_limpo] = item_atualizado
        self._revalidar_cupons()
        return item_atualizado

    def remover_produto(self, produto_id: str) -> ItemCarrinho:
        """Remove um produto do carrinho pelo seu identificador."""
        id_limpo = _validar_texto_nao_vazio(produto_id, "produto_id")
        if id_limpo not in self._itens:
            raise ErroItemNaoEncontrado(f"Produto '{id_limpo}' não encontrado no carrinho.")

        removido = self._itens.pop(id_limpo)
        self._revalidar_cupons()
        return removido

    def obter_item(self, produto_id: str) -> ItemCarrinho:
        """Obtém o item associado ao identificador informado."""
        id_limpo = _validar_texto_nao_vazio(produto_id, "produto_id")
        if id_limpo not in self._itens:
            raise ErroItemNaoEncontrado(f"Produto '{id_limpo}' não encontrado no carrinho.")
        return self._itens[id_limpo]

    def limpar(self) -> None:
        """Remove todos os itens e cupons do carrinho."""
        self._itens.clear()
        self._cupons.clear()

    def calcular_subtotal_bruto(self) -> Decimal:
        """Calcula o subtotal bruto de todos os itens no carrinho."""
        total = sum((item.subtotal_bruto for item in self._itens.values()), ZERO)
        return _arredondar_moeda(total)

    def calcular_peso_total(self) -> Decimal:
        """Calcula o peso total em quilogramas dos itens presentes no carrinho."""
        return sum((item.peso_total_kg for item in self._itens.values()), Decimal("0"))

    def _subtotais_por_categoria(self) -> dict[str, Decimal]:
        subtotais: dict[str, Decimal] = {}
        for item in self._itens.values():
            chave = _chave_categoria(item.produto.categoria)
            subtotais[chave] = _arredondar_moeda(subtotais.get(chave, ZERO) + item.subtotal_bruto)
        return subtotais

    def _cupom_elegivel_para_estado_atual(self, cupom: Cupom) -> tuple[bool, str | None]:
        if not self._itens:
            return False, "Não é possível aplicar cupom em um carrinho vazio."

        subtotal = self.calcular_subtotal_bruto()
        if subtotal <= ZERO:
            return False, "O carrinho não possui valor elegível para desconto."

        if cupom.valor_minimo is not None and subtotal < cupom.valor_minimo:
            return (
                False,
                f"Cupom '{cupom.codigo}' exige valor mínimo de compra de R$ {cupom.valor_minimo:.2f}.",
            )

        if cupom.categoria_elegivel is not None:
            chave_cat = _chave_categoria(cupom.categoria_elegivel)
            subtotais = self._subtotais_por_categoria()
            if subtotais.get(chave_cat, ZERO) <= ZERO:
                return (
                    False,
                    f"Cupom '{cupom.codigo}' requer itens elegíveis da categoria '{chave_cat}'.",
                )

        return True, None

    def _revalidar_cupons(self) -> None:
        if not self._cupons:
            return
        cupons_validos: list[Cupom] = []
        for cupom in self._cupons:
            elegivel, _ = self._cupom_elegivel_para_estado_atual(cupom)
            if elegivel:
                cupons_validos.append(cupom)
        self._cupons = cupons_validos

    def aplicar_cupom(self, cupom: Cupom) -> None:
        """Aplica um cupom ao carrinho após validar duplicidade, conflitos e elegibilidade."""
        if not isinstance(cupom, Cupom):
            raise ErroValidacao("'cupom' deve ser uma instância de Cupom.")

        if any(existente.codigo == cupom.codigo for existente in self._cupons):
            raise ErroCupom(f"O cupom '{cupom.codigo}' já foi aplicado ao carrinho.")

        if self._cupons:
            if any(existente.exclusivo for existente in self._cupons):
                exclusivo_atual = next(c.codigo for c in self._cupons if c.exclusivo)
                raise ErroCupom(
                    f"Não é possível aplicar '{cupom.codigo}': o cupom exclusivo '{exclusivo_atual}' já está ativo."
                )
            if cupom.exclusivo:
                raise ErroCupom(
                    f"O cupom exclusivo '{cupom.codigo}' não pode ser combinado com outros cupons."
                )

        elegivel, motivo = self._cupom_elegivel_para_estado_atual(cupom)
        if not elegivel:
            raise ErroCupom(motivo or f"Cupom '{cupom.codigo}' não é elegível para este carrinho.")

        self._cupons.append(cupom)

    def remover_cupom(self, codigo: str) -> Cupom:
        """Remove um cupom aplicado pelo seu código."""
        codigo_limpo = _validar_texto_nao_vazio(codigo, "codigo").upper()
        for indice, cupom in enumerate(self._cupons):
            if cupom.codigo == codigo_limpo:
                return self._cupons.pop(indice)
        raise ErroCupom(f"Cupom '{codigo_limpo}' não está aplicado ao carrinho.")

    def _calcular_descontos_detalhados(
        self,
    ) -> tuple[tuple[ResumoDescontoCupom, ...], dict[str, Decimal]]:
        subtotais = self._subtotais_por_categoria()
        subtotal_bruto_total = _arredondar_moeda(sum(subtotais.values(), ZERO))
        restante_por_categoria = dict(subtotais)
        desconto_por_categoria: dict[str, Decimal] = {cat: ZERO for cat in subtotais}
        desconto_por_cupom: dict[str, Decimal] = {}

        cupons_categoria = [c for c in self._cupons if c.categoria_elegivel is not None]
        cupons_gerais = [c for c in self._cupons if c.categoria_elegivel is None]

        # Primeiro aplica cupons restritos a categoria para evitar extrapolação na categoria.
        for cupom in cupons_categoria:
            cat = _chave_categoria(cupom.categoria_elegivel)  # type: ignore[arg-type]
            base_bruta = subtotais.get(cat, ZERO)
            restante_cat = restante_por_categoria.get(cat, ZERO)
            nominal = cupom.calcular_desconto_nominal(base_bruta)
            efetivo = _arredondar_moeda(min(nominal, restante_cat))
            restante_por_categoria[cat] = _arredondar_moeda(restante_cat - efetivo)
            desconto_por_categoria[cat] = _arredondar_moeda(
                desconto_por_categoria.get(cat, ZERO) + efetivo
            )
            desconto_por_cupom[cupom.codigo] = efetivo

        # Em seguida distribui cupons gerais proporcionalmente ao saldo restante por categoria.
        for cupom in cupons_gerais:
            restante_total = _arredondar_moeda(sum(restante_por_categoria.values(), ZERO))
            nominal = cupom.calcular_desconto_nominal(subtotal_bruto_total)
            efetivo = _arredondar_moeda(min(nominal, restante_total))
            distribuicao = _distribuir_proporcionalmente(efetivo, restante_por_categoria)
            for cat, parcela in distribuicao.items():
                restante_por_categoria[cat] = _arredondar_moeda(
                    restante_por_categoria[cat] - parcela
                )
                desconto_por_categoria[cat] = _arredondar_moeda(
                    desconto_por_categoria[cat] + parcela
                )
            desconto_por_cupom[cupom.codigo] = efetivo

        discriminados = tuple(
            ResumoDescontoCupom(
                codigo=cupom.codigo,
                tipo=cupom.tipo,  # type: ignore[arg-type]
                modo=cupom.modo,  # type: ignore[arg-type]
                valor_configurado=cupom.valor,
                categoria_elegivel=(
                    _chave_categoria(cupom.categoria_elegivel)
                    if cupom.categoria_elegivel is not None
                    else None
                ),
                valor_desconto=desconto_por_cupom.get(cupom.codigo, ZERO),
            )
            for cupom in self._cupons
        )
        return discriminados, desconto_por_categoria

    def calcular_desconto_total(self) -> Decimal:
        """Retorna o somatório dos descontos aplicados, limitado ao subtotal bruto."""
        discriminados, _ = self._calcular_descontos_detalhados()
        return _arredondar_moeda(sum((d.valor_desconto for d in discriminados), ZERO))

    def calcular_valor_liquido(self) -> Decimal:
        """Retorna o valor líquido dos itens após todos os descontos."""
        liquido = self.calcular_subtotal_bruto() - self.calcular_desconto_total()
        return _arredondar_moeda(max(ZERO, liquido))

    def calcular_impostos(self) -> dict[str, ResumoImpostoCategoria]:
        """Calcula os impostos discriminados por categoria considerando descontos proporcionais."""
        subtotais = self._subtotais_por_categoria()
        _, descontos_por_categoria = self._calcular_descontos_detalhados()
        return self._calculadora_impostos.calcular(subtotais, descontos_por_categoria)

    def calcular_frete(
        self,
        modalidade: ModalidadeFrete | str | None = None,
    ) -> tuple[Decimal, bool]:
        """Calcula o valor do frete e indica se houve isenção por frete grátis."""
        modalidade_efetiva = (
            _normalizar_enum(modalidade, ModalidadeFrete, "modalidade")
            if modalidade is not None
            else self._modalidade_frete
        )
        return self._calculadora_frete.calcular(
            peso_total_kg=self.calcular_peso_total(),
            valor_liquido=self.calcular_valor_liquido(),
            modalidade=modalidade_efetiva,
            possui_itens=bool(self._itens),
        )

    def gerar_resumo(
        self,
        modalidade_frete: ModalidadeFrete | str | None = None,
    ) -> ResumoCompra:
        """Gera o resumo completo e estruturado da compra."""
        modalidade_efetiva = (
            _normalizar_enum(modalidade_frete, ModalidadeFrete, "modalidade_frete")
            if modalidade_frete is not None
            else self._modalidade_frete
        )

        itens_resumo = tuple(
            ResumoItem(
                produto_id=item.produto.id,
                nome=item.produto.nome,
                categoria=_chave_categoria(item.produto.categoria),
                quantidade=item.quantidade,
                preco_unitario=item.produto.preco_unitario,
                peso_unitario_kg=item.produto.peso_kg,
                peso_total_kg=item.peso_total_kg,
                subtotal_bruto=item.subtotal_bruto,
            )
            for item in self._itens.values()
        )

        subtotal_bruto = self.calcular_subtotal_bruto()
        descontos_discriminados, descontos_por_categoria = self._calcular_descontos_detalhados()
        desconto_total = _arredondar_moeda(
            sum((d.valor_desconto for d in descontos_discriminados), ZERO)
        )
        subtotal_liquido = _arredondar_moeda(max(ZERO, subtotal_bruto - desconto_total))

        subtotais_categoria = self._subtotais_por_categoria()
        impostos_por_categoria = self._calculadora_impostos.calcular(
            subtotais_categoria, descontos_por_categoria
        )
        imposto_total = _arredondar_moeda(
            sum((imp.valor_imposto for imp in impostos_por_categoria.values()), ZERO)
        )

        peso_total_kg = self.calcular_peso_total()
        valor_frete, frete_gratis = self._calculadora_frete.calcular(
            peso_total_kg=peso_total_kg,
            valor_liquido=subtotal_liquido,
            modalidade=modalidade_efetiva,
            possui_itens=bool(self._itens),
        )

        total_final = _arredondar_moeda(subtotal_liquido + imposto_total + valor_frete)

        return ResumoCompra(
            itens=itens_resumo,
            subtotal_bruto=subtotal_bruto,
            descontos_discriminados=descontos_discriminados,
            desconto_total=desconto_total,
            subtotal_liquido=subtotal_liquido,
            impostos_por_categoria=impostos_por_categoria,
            imposto_total=imposto_total,
            modalidade_frete=modalidade_efetiva,
            peso_total_kg=peso_total_kg,
            valor_frete=valor_frete,
            frete_gratis=frete_gratis,
            total_final=total_final,
        )


if __name__ == "__main__":
    livro = Produto("LIV-001", "Clean Code", 100.00, CategoriaProduto.LIVROS, 0.6)
    eletronico = Produto("ELE-001", "Fone Bluetooth", 200.00, CategoriaProduto.ELETRONICOS, 0.4)
    alimento = Produto("ALI-001", "Café Especial", 50.00, CategoriaProduto.ALIMENTOS, 0.5)
    vestuario = Produto("VES-001", "Camiseta Algodão", 80.00, CategoriaProduto.VESTUARIO, 0.3)

    carrinho = CarrinhoCompras()
    carrinho.adicionar_produto(livro, 1)
    carrinho.adicionar_produto(eletronico, 1)
    carrinho.adicionar_produto(alimento, 2)
    carrinho.adicionar_produto(vestuario, 1)
    carrinho.atualizar_quantidade("VES-001", 2)
    carrinho.remover_produto("VES-001")

    cupom_categoria = Cupom(
        codigo="TECH10",
        tipo=TipoDesconto.PERCENTUAL,
        valor=10,
        modo=ModoCupom.CUMULATIVO,
        categoria_elegivel=CategoriaProduto.ELETRONICOS,
    )
    cupom_geral = Cupom(
        codigo="BEMVINDO38",
        tipo=TipoDesconto.VALOR_FIXO,
        valor=38,
        modo=ModoCupom.CUMULATIVO,
        valor_minimo=200,
    )

    carrinho.aplicar_cupom(cupom_categoria)
    carrinho.aplicar_cupom(cupom_geral)

    resumo_padrao = carrinho.gerar_resumo(ModalidadeFrete.PADRAO)
    assert resumo_padrao.subtotal_bruto == Decimal("400.00")
    assert resumo_padrao.desconto_total == Decimal("58.00")
    assert resumo_padrao.subtotal_liquido == Decimal("342.00")
    assert resumo_padrao.impostos_por_categoria["livros"].valor_imposto == Decimal("0.00")
    assert resumo_padrao.impostos_por_categoria["eletronicos"].valor_imposto == Decimal("29.16")
    assert resumo_padrao.impostos_por_categoria["alimentos"].valor_imposto == Decimal("6.30")
    assert resumo_padrao.imposto_total == Decimal("35.46")
    assert resumo_padrao.frete_gratis is True
    assert resumo_padrao.valor_frete == Decimal("0.00")
    assert resumo_padrao.total_final == Decimal("377.46")

    resumo_expresso = carrinho.gerar_resumo(ModalidadeFrete.EXPRESSA)
    assert resumo_expresso.frete_gratis is False
    assert resumo_expresso.valor_frete == Decimal("40.00")
    assert resumo_expresso.total_final == Decimal("417.46")

    print("Resumo (Frete Padrão):", resumo_padrao.para_dict())
    print("Resumo (Frete Expresso):", resumo_expresso.para_dict())
