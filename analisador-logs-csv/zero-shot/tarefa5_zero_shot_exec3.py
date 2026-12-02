"""Sistema orientado a objetos para análise de logs/vendas em formato CSV."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import io
import itertools
import json
from pathlib import Path
import re
from typing import Any, Iterable, Optional, Sequence, TextIO, Union
import unicodedata

__all__ = [
    "AgregacaoGrupo",
    "AnalisadorVendas",
    "CriterioRanking",
    "ErroAnalisadorVendas",
    "ErroCabecalhoCSV",
    "ErroRegistro",
    "FiltroVendas",
    "ItemRankingProduto",
    "LeitorCSVVendas",
    "MetricasGerais",
    "PeriodoAnalisado",
    "RegistroVenda",
    "RelatorioVendas",
    "ResultadoLeituraCSV",
    "ResumoQualidadeDados",
    "StatusVenda",
    "ValidadorRegistroVenda",
]


CAMPOS_OBRIGATORIOS: tuple[str, ...] = (
    "id_transacao",
    "data_hora",
    "produto",
    "categoria",
    "quantidade",
    "preco_unitario",
    "regiao",
    "status",
)

_FORMATOS_SOMENTE_DATA: tuple[str, ...] = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%Y/%m/%d",
)

_FORMATOS_DATA_HORA: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
)

_ALIASES_POR_CAMPO: dict[str, tuple[str, ...]] = {
    "id_transacao": (
        "id_transacao",
        "id",
        "identificador",
        "identificador_transacao",
        "identificador_da_transacao",
        "transacao_id",
        "transaction_id",
        "codigo",
        "cod_transacao",
    ),
    "data_hora": (
        "data_hora",
        "data",
        "datahora",
        "timestamp",
        "datetime",
        "date",
        "data_venda",
        "data_da_venda",
        "data_transacao",
    ),
    "produto": (
        "produto",
        "product",
        "nome_produto",
        "nome_do_produto",
        "item",
        "descricao_produto",
    ),
    "categoria": (
        "categoria",
        "category",
        "cat",
    ),
    "quantidade": (
        "quantidade",
        "qtd",
        "qtde",
        "qty",
        "quantity",
        "itens",
    ),
    "preco_unitario": (
        "preco_unitario",
        "preco",
        "valor_unitario",
        "unit_price",
        "price",
        "valor",
    ),
    "regiao": (
        "regiao",
        "region",
        "localidade",
    ),
    "status": (
        "status",
        "status_venda",
        "status_da_venda",
        "situacao",
        "estado",
    ),
}


def _normalizar_espacos(texto: str) -> str:
    """Colapsa múltiplos espaços em branco e remove espaços das extremidades."""
    return " ".join(texto.strip().split())


def _normalizar_chave_texto(texto: str) -> str:
    """Normaliza texto removendo acentos, espaços extras e diferenças de caixa."""
    sem_espacos = _normalizar_espacos(texto)
    nfkd = unicodedata.normalize("NFKD", sem_espacos)
    sem_acentos = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return sem_acentos.casefold()


def _normalizar_chave_identificador(texto: str) -> str:
    """Normaliza identificadores (cabeçalhos ou status) usando underscores."""
    limpa = texto.lstrip("\ufeff")
    sem_acentos = _normalizar_chave_texto(limpa)
    normalizada = re.sub(r"[\s\-/]+", "_", sem_acentos)
    return re.sub(r"_+", "_", normalizada).strip("_")


_MAPA_ALIASES_CABECALHO: dict[str, str] = {
    alias: campo
    for campo, aliases in _ALIASES_POR_CAMPO.items()
    for alias in aliases
}


class ErroAnalisadorVendas(Exception):
    """Exceção base para erros do analisador de vendas."""


class ErroCabecalhoCSV(ErroAnalisadorVendas, ValueError):
    """Erro lançado quando o cabeçalho do CSV é ausente ou inválido."""


class StatusVenda(str, Enum):
    """Status padronizados aceitos por padrão nos registros de vendas."""

    CONCLUIDA = "concluida"
    APROVADA = "aprovada"
    PENDENTE = "pendente"
    EM_PROCESSAMENTO = "em_processamento"
    CANCELADA = "cancelada"
    ESTORNADA = "estornada"
    REEMBOLSADA = "reembolsada"

    @classmethod
    def resolver(cls, valor: str) -> Optional["StatusVenda"]:
        """Resolve uma string (com variações comuns) para um StatusVenda."""
        chave = _normalizar_chave_identificador(valor)
        return _ALIASES_STATUS.get(chave)


_ALIASES_STATUS: dict[str, StatusVenda] = {
    "concluida": StatusVenda.CONCLUIDA,
    "concluido": StatusVenda.CONCLUIDA,
    "finalizada": StatusVenda.CONCLUIDA,
    "finalizado": StatusVenda.CONCLUIDA,
    "completed": StatusVenda.CONCLUIDA,
    "complete": StatusVenda.CONCLUIDA,
    "aprovada": StatusVenda.APROVADA,
    "aprovado": StatusVenda.APROVADA,
    "approved": StatusVenda.APROVADA,
    "pago": StatusVenda.APROVADA,
    "paga": StatusVenda.APROVADA,
    "paid": StatusVenda.APROVADA,
    "pendente": StatusVenda.PENDENTE,
    "pending": StatusVenda.PENDENTE,
    "aguardando": StatusVenda.PENDENTE,
    "em_processamento": StatusVenda.EM_PROCESSAMENTO,
    "processando": StatusVenda.EM_PROCESSAMENTO,
    "processing": StatusVenda.EM_PROCESSAMENTO,
    "cancelada": StatusVenda.CANCELADA,
    "cancelado": StatusVenda.CANCELADA,
    "canceled": StatusVenda.CANCELADA,
    "cancelled": StatusVenda.CANCELADA,
    "estornada": StatusVenda.ESTORNADA,
    "estornado": StatusVenda.ESTORNADA,
    "reembolsada": StatusVenda.REEMBOLSADA,
    "reembolsado": StatusVenda.REEMBOLSADA,
    "refunded": StatusVenda.REEMBOLSADA,
}


class CriterioRanking(str, Enum):
    """Critérios de ordenação para o ranking de produtos mais vendidos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"
    AMBOS = "ambos"

    @classmethod
    def resolver(cls, valor: Union["CriterioRanking", str]) -> "CriterioRanking":
        """Converte string ou CriterioRanking para o enum correspondente."""
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str):
            raise TypeError("O critério de ranking deve ser uma string ou CriterioRanking.")
        chave = _normalizar_chave_identificador(valor)
        for item in cls:
            if item.value == chave:
                return item
        raise ValueError(
            f"Critério de ranking inválido: '{valor}'. "
            "Use 'receita', 'quantidade' ou 'ambos'."
        )


def _valor_status_str(status: Union[StatusVenda, str]) -> str:
    """Obtém a representação textual canônica de um status."""
    return status.value if isinstance(status, Enum) else str(status)


def _arredondar_moeda(valor: Decimal) -> float:
    """Converte Decimal monetário para float com duas casas decimais."""
    return float(valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _arredondar_percentual(parte: Decimal, total: Decimal) -> float:
    """Calcula percentual arredondado em duas casas decimais com proteção a zero."""
    if total <= Decimal("0"):
        return 0.0
    percentual = (parte / total) * Decimal("100")
    return float(percentual.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _formatar_moeda_br(valor: Decimal) -> str:
    """Formata um valor monetário no padrão brasileiro sem depender de locale."""
    arredondado = valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    formatado = f"{arredondado:,.2f}"
    return "R$ " + formatado.replace(",", "X").replace(".", ",").replace("X", ".")


def _formatar_percentual_br(valor: float) -> str:
    """Formata percentual com vírgula decimal."""
    return f"{valor:.2f}%".replace(".", ",")


def _parsear_data_hora_str(texto: str) -> tuple[datetime, bool]:
    """Analisa string de data/hora retornando (datetime, possui_componente_hora)."""
    limpo = texto.strip()
    if not limpo:
        raise ValueError("Data/hora vazia.")

    for fmt in _FORMATOS_SOMENTE_DATA:
        try:
            return datetime.strptime(limpo, fmt), False
        except ValueError:
            continue

    for fmt in _FORMATOS_DATA_HORA:
        try:
            return datetime.strptime(limpo, fmt), True
        except ValueError:
            continue

    iso = limpo[:-1] + "+00:00" if limpo.endswith(("Z", "z")) else limpo
    if "-" in iso:
        try:
            dt = datetime.fromisoformat(iso)
            tem_hora = (":" in iso) or ("T" in iso.upper())
            return dt, tem_hora
        except ValueError:
            pass

    raise ValueError(f"Data/hora em formato inválido: '{texto}'.")


def _comparar_datetimes(a: datetime, b: datetime) -> int:
    """Compara dois datetimes tratando combinações entre naive e timezone-aware."""
    if (a.tzinfo is None) == (b.tzinfo is None):
        return -1 if a < b else (1 if a > b else 0)
    if a.tzinfo is not None:
        b_alinhado = b.replace(tzinfo=a.tzinfo)
        return -1 if a < b_alinhado else (1 if a > b_alinhado else 0)
    a_alinhado = a.replace(tzinfo=b.tzinfo)
    return -1 if a_alinhado < b else (1 if a_alinhado > b else 0)


def _chave_ordenacao_datetime(dt: datetime) -> datetime:
    """Gera chave comparável em UTC naive para cálculo seguro de min/max."""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parsear_inteiro_positivo(texto: str) -> int:
    """Converte string para inteiro estritamente positivo."""
    if not re.fullmatch(r"[+-]?\d+", texto):
        raise ValueError(
            f"Quantidade inválida (esperado número inteiro): '{texto}'."
        )
    valor = int(texto)
    if valor <= 0:
        raise ValueError(
            f"Quantidade deve ser maior que zero (recebido: {valor})."
        )
    return valor


def _parsear_decimal_positivo(texto: str) -> Decimal:
    """Converte string monetária (ponto ou vírgula) para Decimal estritamente positivo."""
    if "_" in texto:
        raise ValueError(f"Preço unitário em formato inválido: '{texto}'.")

    normalizado: Optional[str] = None
    if re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", texto):
        normalizado = texto
    elif re.fullmatch(r"[+-]?(?:\d+,\d+|,\d+)", texto):
        normalizado = texto.replace(",", ".")
    elif re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+,\d+", texto):
        normalizado = texto.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+\.\d+", texto):
        normalizado = texto.replace(",", "")

    if normalizado is None:
        raise ValueError(
            f"Preço unitário não conversível para número: '{texto}'."
        )

    try:
        valor = Decimal(normalizado)
    except InvalidOperation as exc:
        raise ValueError(f"Preço unitário inválido: '{texto}'.") from exc

    if not valor.is_finite():
        raise ValueError(f"Preço unitário deve ser finito: '{texto}'.")
    if valor <= Decimal("0"):
        raise ValueError(
            f"Preço unitário deve ser maior que zero (recebido: {valor})."
        )
    return valor


def _parsear_limite_data(
    valor: Optional[Union[datetime, date, str]],
    *,
    eh_fim: bool,
) -> Optional[datetime]:
    """Converte limite de data para datetime inclusivo."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor
    if isinstance(valor, date):
        return datetime.combine(valor, time.max if eh_fim else time.min)
    if isinstance(valor, str):
        limpo = valor.strip()
        if not limpo:
            return None
        dt, tem_hora = _parsear_data_hora_str(limpo)
        if tem_hora:
            return dt
        return datetime.combine(dt.date(), time.max if eh_fim else time.min)
    raise TypeError(
        "Os filtros de data devem ser datetime, date, string ou None."
    )


def _extrair_lista_exibicao(
    valor: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]],
) -> Optional[list[str]]:
    """Extrai representação legível dos filtros informados pelo usuário."""
    if valor is None:
        return None
    if isinstance(valor, Enum):
        return [_valor_status_str(valor)]
    if isinstance(valor, str):
        limpo = _normalizar_espacos(valor)
        return [limpo] if limpo else None
    if isinstance(valor, Iterable):
        itens = [
            _valor_status_str(item) if isinstance(item, Enum) else _normalizar_espacos(str(item))
            for item in valor
        ]
        return [item for item in itens if item]
    raise TypeError("Valor de filtro inválido: esperado string ou iterável.")


@dataclass(frozen=True)
class RegistroVenda:
    """Representa uma transação de venda validada."""

    id_transacao: str
    data_hora: datetime
    produto: str
    categoria: str
    quantidade: int
    preco_unitario: Decimal
    regiao: str
    status: str

    @property
    def valor_total(self) -> Decimal:
        """Retorna a receita gerada pela transação (quantidade * preço unitário)."""
        return Decimal(self.quantidade) * self.preco_unitario

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa o registro para dicionário compatível com JSON."""
        return {
            "id_transacao": self.id_transacao,
            "data_hora": self.data_hora.isoformat(),
            "produto": self.produto,
            "categoria": self.categoria,
            "quantidade": self.quantidade,
            "preco_unitario": _arredondar_moeda(self.preco_unitario),
            "valor_total": _arredondar_moeda(self.valor_total),
            "regiao": self.regiao,
            "status": _valor_status_str(self.status),
        }


@dataclass(frozen=True)
class ErroRegistro:
    """Registra uma linha descartada durante a leitura de CSV."""

    numero_linha: int
    dados_brutos: str
    motivo: str

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa o erro para dicionário compatível com JSON."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class ResultadoLeituraCSV:
    """Resultado consolidado do processamento de uma fonte CSV."""

    registros: tuple[RegistroVenda, ...]
    erros: tuple[ErroRegistro, ...]
    linhas_processadas: int
    ids_validos: frozenset[str]


@dataclass(frozen=True)
class ResumoQualidadeDados:
    """Sumário de qualidade dos dados carregados do CSV."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: tuple[ErroRegistro, ...]

    @property
    def taxa_aproveitamento_percentual(self) -> float:
        """Percentual de linhas válidas em relação ao total processado."""
        if self.linhas_processadas == 0:
            return 0.0
        return round((self.linhas_validas / self.linhas_processadas) * 100, 2)

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa o sumário de qualidade para dicionário compatível com JSON."""
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "taxa_aproveitamento_percentual": self.taxa_aproveitamento_percentual,
            "erros": [erro.para_dicionario() for erro in self.erros],
        }


@dataclass(frozen=True)
class FiltroVendas:
    """Critérios opcionais para filtragem de registros de vendas."""

    data_inicio: Optional[Union[datetime, date, str]] = None
    data_fim: Optional[Union[datetime, date, str]] = None
    categoria: Optional[Union[str, Iterable[str]]] = None
    regiao: Optional[Union[str, Iterable[str]]] = None
    status: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]] = None

    def __post_init__(self) -> None:
        dt_inicio = _parsear_limite_data(self.data_inicio, eh_fim=False)
        dt_fim = _parsear_limite_data(self.data_fim, eh_fim=True)
        if dt_inicio is not None and dt_fim is not None:
            if _comparar_datetimes(dt_inicio, dt_fim) > 0:
                raise ValueError(
                    "O filtro 'data_inicio' não pode ser posterior a 'data_fim'."
                )
        object.__setattr__(self, "_dt_inicio", dt_inicio)
        object.__setattr__(self, "_dt_fim", dt_fim)
        object.__setattr__(
            self, "_categorias_exibicao", _extrair_lista_exibicao(self.categoria)
        )
        object.__setattr__(
            self, "_regioes_exibicao", _extrair_lista_exibicao(self.regiao)
        )
        object.__setattr__(
            self, "_status_exibicao", _extrair_lista_exibicao(self.status)
        )

    @property
    def dt_inicio_resolvida(self) -> Optional[datetime]:
        """Data/hora inicial resolvida do filtro."""
        return getattr(self, "_dt_inicio")

    @property
    def dt_fim_resolvida(self) -> Optional[datetime]:
        """Data/hora final resolvida do filtro."""
        return getattr(self, "_dt_fim")

    def corresponde(
        self,
        registro: RegistroVenda,
        *,
        usar_aliases_status_padrao: bool = True,
    ) -> bool:
        """Verifica se um registro atende a todos os critérios do filtro."""
        dt_inicio = self.dt_inicio_resolvida
        if dt_inicio is not None and _comparar_datetimes(registro.data_hora, dt_inicio) < 0:
            return False

        dt_fim = self.dt_fim_resolvida
        if dt_fim is not None and _comparar_datetimes(registro.data_hora, dt_fim) > 0:
            return False

        categorias = getattr(self, "_categorias_exibicao")
        if categorias is not None:
            chaves_cat = {_normalizar_chave_texto(c) for c in categorias}
            if _normalizar_chave_texto(registro.categoria) not in chaves_cat:
                return False

        regioes = getattr(self, "_regioes_exibicao")
        if regioes is not None:
            chaves_reg = {_normalizar_chave_texto(r) for r in regioes}
            if _normalizar_chave_texto(registro.regiao) not in chaves_reg:
                return False

        lista_status = getattr(self, "_status_exibicao")
        if lista_status is not None:
            chaves_status = self._resolver_chaves_status(
                lista_status, usar_aliases_status_padrao
            )
            chave_reg_status = _normalizar_chave_identificador(
                _valor_status_str(registro.status)
            )
            if chave_reg_status not in chaves_status:
                return False

        return True

    @staticmethod
    def _resolver_chaves_status(
        valores: Sequence[str],
        usar_aliases_status_padrao: bool,
    ) -> frozenset[str]:
        chaves: set[str] = set()
        for item in valores:
            if usar_aliases_status_padrao:
                resolvido = StatusVenda.resolver(item)
                if resolvido is not None:
                    chaves.add(resolvido.value)
                    continue
            chaves.add(_normalizar_chave_identificador(item))
        return frozenset(chaves)

    def resumo_filtros(self) -> dict[str, Any]:
        """Retorna dicionário descritivo dos filtros configurados."""
        return {
            "data_inicio": (
                self.dt_inicio_resolvida.isoformat()
                if self.dt_inicio_resolvida is not None
                else None
            ),
            "data_fim": (
                self.dt_fim_resolvida.isoformat()
                if self.dt_fim_resolvida is not None
                else None
            ),
            "categoria": getattr(self, "_categorias_exibicao"),
            "regiao": getattr(self, "_regioes_exibicao"),
            "status": getattr(self, "_status_exibicao"),
        }


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas financeiras e operacionais consolidadas sobre dados filtrados."""

    receita_total: Decimal
    quantidade_total_itens: int
    numero_transacoes_validas: int
    ticket_medio: Decimal

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa as métricas gerais para dicionário compatível com JSON."""
        return {
            "receita_total": _arredondar_moeda(self.receita_total),
            "quantidade_total_itens": self.quantidade_total_itens,
            "numero_transacoes_validas": self.numero_transacoes_validas,
            "ticket_medio": _arredondar_moeda(self.ticket_medio),
        }


@dataclass(frozen=True)
class AgregacaoGrupo:
    """Métricas agregadas para uma categoria ou região."""

    nome: str
    receita: Decimal
    quantidade: int
    numero_transacoes: int
    participacao_receita_percentual: float

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa a agregação para dicionário compatível com JSON."""
        return {
            "receita": _arredondar_moeda(self.receita),
            "quantidade": self.quantidade,
            "numero_transacoes": self.numero_transacoes,
            "participacao_receita_percentual": self.participacao_receita_percentual,
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Entrada do ranking de produtos mais vendidos."""

    posicao: int
    produto: str
    quantidade: int
    receita: Decimal
    numero_transacoes: int

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa o item do ranking para dicionário compatível com JSON."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "quantidade": self.quantidade,
            "receita": _arredondar_moeda(self.receita),
            "numero_transacoes": self.numero_transacoes,
        }


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Metadados temporais e de filtragem do relatório."""

    filtro_data_inicio: Optional[str]
    filtro_data_fim: Optional[str]
    data_primeira_transacao: Optional[str]
    data_ultima_transacao: Optional[str]
    filtros_aplicados: dict[str, Any]

    def para_dicionario(self) -> dict[str, Any]:
        """Serializa o período analisado para dicionário compatível com JSON."""
        return {
            "filtro_data_inicio": self.filtro_data_inicio,
            "filtro_data_fim": self.filtro_data_fim,
            "data_primeira_transacao": self.data_primeira_transacao,
            "data_ultima_transacao": self.data_ultima_transacao,
            "filtros_aplicados": dict(self.filtros_aplicados),
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado completo de análise de vendas e qualidade dos dados."""

    periodo_analisado: PeriodoAnalisado
    metricas_gerais: MetricasGerais
    por_categoria: dict[str, AgregacaoGrupo]
    por_regiao: dict[str, AgregacaoGrupo]
    criterio_ranking: CriterioRanking
    top_n: int
    ranking_por_receita: Optional[tuple[ItemRankingProduto, ...]]
    ranking_por_quantidade: Optional[tuple[ItemRankingProduto, ...]]
    qualidade_dados: ResumoQualidadeDados

    def para_dicionario(self) -> dict[str, Any]:
        """Retorna o relatório completo como dicionário compatível com JSON."""
        ranking: dict[str, Any] = {
            "top_n": self.top_n,
            "criterio": self.criterio_ranking.value,
        }
        if self.ranking_por_receita is not None:
            ranking["por_receita"] = [
                item.para_dicionario() for item in self.ranking_por_receita
            ]
        if self.ranking_por_quantidade is not None:
            ranking["por_quantidade"] = [
                item.para_dicionario() for item in self.ranking_por_quantidade
            ]

        return {
            "periodo_analisado": self.periodo_analisado.para_dicionario(),
            "metricas_gerais": self.metricas_gerais.para_dicionario(),
            "por_categoria": {
                nome: grupo.para_dicionario()
                for nome, grupo in self.por_categoria.items()
            },
            "por_regiao": {
                nome: grupo.para_dicionario()
                for nome, grupo in self.por_regiao.items()
            },
            "ranking_produtos": ranking,
            "qualidade_dados": self.qualidade_dados.para_dicionario(),
        }

    def para_json(self, indent: int = 2, ensure_ascii: bool = False) -> str:
        """Serializa o relatório estruturado em formato JSON."""
        return json.dumps(
            self.para_dicionario(),
            indent=indent,
            ensure_ascii=ensure_ascii,
        )

    def para_texto(self) -> str:
        """Renderiza representação textual legível do relatório."""
        largura = 76
        separador = "=" * largura
        linhas: list[str] = [
            separador,
            "RELATÓRIO DE ANÁLISE DE VENDAS".center(largura),
            separador,
            "",
            "[Período Analisado e Filtros]",
            f"- Filtro data início       : {self.periodo_analisado.filtro_data_inicio or 'Não especificado'}",
            f"- Filtro data fim          : {self.periodo_analisado.filtro_data_fim or 'Não especificado'}",
            f"- Primeira transação       : {self.periodo_analisado.data_primeira_transacao or 'N/A'}",
            f"- Última transação         : {self.periodo_analisado.data_ultima_transacao or 'N/A'}",
            f"- Filtro categoria         : {self._formatar_lista_filtro(self.periodo_analisado.filtros_aplicados.get('categoria'), 'Todas')}",
            f"- Filtro região            : {self._formatar_lista_filtro(self.periodo_analisado.filtros_aplicados.get('regiao'), 'Todas')}",
            f"- Filtro status            : {self._formatar_lista_filtro(self.periodo_analisado.filtros_aplicados.get('status'), 'Todos')}",
            "",
            "[Métricas Gerais]",
            f"- Receita total            : {_formatar_moeda_br(self.metricas_gerais.receita_total)}",
            f"- Quantidade total itens   : {self.metricas_gerais.quantidade_total_itens}",
            f"- Transações válidas       : {self.metricas_gerais.numero_transacoes_validas}",
            f"- Ticket médio             : {_formatar_moeda_br(self.metricas_gerais.ticket_medio)}",
            "",
            "[Detalhamento por Categoria]",
        ]

        linhas.extend(
            self._renderizar_tabela_agregacao("Categoria", self.por_categoria)
        )
        linhas.extend(["", "[Detalhamento por Região]"])
        linhas.extend(self._renderizar_tabela_agregacao("Região", self.por_regiao))

        if self.ranking_por_receita is not None:
            linhas.extend(
                [
                    "",
                    f"[Ranking de Produtos - Top {self.top_n} por Receita]",
                    *self._renderizar_tabela_ranking(self.ranking_por_receita),
                ]
            )

        if self.ranking_por_quantidade is not None:
            linhas.extend(
                [
                    "",
                    f"[Ranking de Produtos - Top {self.top_n} por Quantidade]",
                    *self._renderizar_tabela_ranking(self.ranking_por_quantidade),
                ]
            )

        linhas.extend(
            [
                "",
                "[Qualidade dos Dados]",
                f"- Linhas processadas       : {self.qualidade_dados.linhas_processadas}",
                f"- Linhas válidas           : {self.qualidade_dados.linhas_validas}",
                f"- Linhas inválidas         : {self.qualidade_dados.linhas_invalidas}",
                f"- Taxa de aproveitamento   : {_formatar_percentual_br(self.qualidade_dados.taxa_aproveitamento_percentual)}",
            ]
        )

        if self.qualidade_dados.erros:
            linhas.append("")
            linhas.append("Erros registrados:")
            for erro in self.qualidade_dados.erros:
                linhas.append(
                    f"  - Linha {erro.numero_linha}: {erro.motivo} | Dados: {erro.dados_brutos}"
                )
        else:
            linhas.append("- Erros registrados        : Nenhum")

        linhas.append(separador)
        return "\n".join(linhas)

    @staticmethod
    def _formatar_lista_filtro(valores: Optional[Sequence[str]], padrao: str) -> str:
        if not valores:
            return padrao
        return ", ".join(valores)

    @classmethod
    def _renderizar_tabela_agregacao(
        cls,
        titulo_coluna: str,
        grupos: dict[str, AgregacaoGrupo],
    ) -> list[str]:
        if not grupos:
            return ["  (Nenhum registro encontrado para o filtro selecionado.)"]

        linhas_tabela = [
            [
                grupo.nome,
                str(grupo.numero_transacoes),
                str(grupo.quantidade),
                _formatar_moeda_br(grupo.receita),
                _formatar_percentual_br(grupo.participacao_receita_percentual),
            ]
            for grupo in grupos.values()
        ]
        return cls._formatar_tabela(
            cabecalhos=[titulo_coluna, "Transações", "Qtd", "Receita", "Part."],
            linhas=linhas_tabela,
            alinhamentos=["<", ">", ">", ">", ">"],
        )

    @classmethod
    def _renderizar_tabela_ranking(
        cls,
        itens: Sequence[ItemRankingProduto],
    ) -> list[str]:
        if not itens:
            return ["  (Nenhum produto vendido para o filtro selecionado.)"]

        linhas_tabela = [
            [
                str(item.posicao),
                item.produto,
                str(item.numero_transacoes),
                str(item.quantidade),
                _formatar_moeda_br(item.receita),
            ]
            for item in itens
        ]
        return cls._formatar_tabela(
            cabecalhos=["#", "Produto", "Transações", "Qtd", "Receita"],
            linhas=linhas_tabela,
            alinhamentos=[">", "<", ">", ">", ">"],
        )

    @staticmethod
    def _formatar_tabela(
        cabecalhos: Sequence[str],
        linhas: Sequence[Sequence[str]],
        alinhamentos: Sequence[str],
    ) -> list[str]:
        larguras = [
            max(len(cabecalhos[idx]), *(len(linha[idx]) for linha in linhas))
            for idx in range(len(cabecalhos))
        ]

        def _linha(celulas: Sequence[str]) -> str:
            partes = [
                f"{celula:{alinhamentos[idx]}{larguras[idx]}}"
                for idx, celula in enumerate(celulas)
            ]
            return " | ".join(partes)

        cabecalho_fmt = _linha(cabecalhos)
        divisor = "-+-".join("-" * largura for largura in larguras)
        return [cabecalho_fmt, divisor, *(_linha(linha) for linha in linhas)]

    def __str__(self) -> str:
        return self.para_texto()


class ValidadorRegistroVenda:
    """Valida e converte linhas CSV em objetos RegistroVenda ou ErroRegistro."""

    def __init__(
        self,
        indices_colunas: dict[str, int],
        total_colunas_cabecalho: int,
        *,
        status_validos: Optional[Iterable[str]] = None,
        rejeitar_ids_duplicados: bool = False,
        ids_existentes: Optional[Iterable[str]] = None,
    ) -> None:
        self._indices_colunas = dict(indices_colunas)
        self._total_colunas_cabecalho = total_colunas_cabecalho
        self._rejeitar_ids_duplicados = rejeitar_ids_duplicados
        self.ids_vistos: set[str] = set(ids_existentes or ())

        if status_validos is not None:
            mapa_custom: dict[str, str] = {}
            for st in status_validos:
                texto = _normalizar_espacos(str(st))
                if texto:
                    mapa_custom[_normalizar_chave_identificador(texto)] = texto
            if not mapa_custom:
                raise ValueError("status_validos deve conter ao menos um status válido.")
            self._status_customizados: Optional[dict[str, str]] = mapa_custom
        else:
            self._status_customizados = None

    def validar_linha(
        self,
        numero_linha: int,
        linha: Sequence[str],
        dados_brutos: str,
    ) -> Union[RegistroVenda, ErroRegistro]:
        """Valida uma linha bruta de dados CSV sem lançar exceções de negócio."""
        if len(linha) < self._total_colunas_cabecalho:
            return ErroRegistro(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo=(
                    f"Colunas faltantes: esperado {self._total_colunas_cabecalho}, "
                    f"encontrado {len(linha)}."
                ),
            )
        if len(linha) > self._total_colunas_cabecalho:
            return ErroRegistro(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo=(
                    f"Colunas extras: esperado {self._total_colunas_cabecalho}, "
                    f"encontrado {len(linha)}."
                ),
            )

        bruto = {
            campo: linha[idx].strip()
            for campo, idx in self._indices_colunas.items()
        }

        motivos: list[str] = []
        campos_vazios = [
            campo for campo in CAMPOS_OBRIGATORIOS if not bruto[campo]
        ]
        if campos_vazios:
            motivos.append(
                f"Campo(s) obrigatório(s) vazio(s): {', '.join(campos_vazios)}."
            )

        id_transacao = _normalizar_espacos(bruto["id_transacao"])
        if id_transacao and self._rejeitar_ids_duplicados and id_transacao in self.ids_vistos:
            motivos.append(
                f"Identificador de transação duplicado: '{id_transacao}'."
            )

        data_hora: Optional[datetime] = None
        if bruto["data_hora"]:
            try:
                data_hora, _ = _parsear_data_hora_str(bruto["data_hora"])
            except ValueError as exc:
                motivos.append(str(exc))

        quantidade: Optional[int] = None
        if bruto["quantidade"]:
            try:
                quantidade = _parsear_inteiro_positivo(bruto["quantidade"])
            except ValueError as exc:
                motivos.append(str(exc))

        preco_unitario: Optional[Decimal] = None
        if bruto["preco_unitario"]:
            try:
                preco_unitario = _parsear_decimal_positivo(bruto["preco_unitario"])
            except ValueError as exc:
                motivos.append(str(exc))

        status_resolvido: Optional[str] = None
        if bruto["status"]:
            status_resolvido = self._validar_status(bruto["status"])
            if status_resolvido is None:
                aceitos = (
                    sorted(set(self._status_customizados.values()))
                    if self._status_customizados is not None
                    else [item.value for item in StatusVenda]
                )
                motivos.append(
                    f"Status desconhecido: '{bruto['status']}'. "
                    f"Valores aceitos: {', '.join(aceitos)}."
                )

        if motivos:
            return ErroRegistro(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo=" ".join(motivos),
            )

        if self._rejeitar_ids_duplicados:
            self.ids_vistos.add(id_transacao)

        assert data_hora is not None
        assert quantidade is not None
        assert preco_unitario is not None
        assert status_resolvido is not None

        return RegistroVenda(
            id_transacao=id_transacao,
            data_hora=data_hora,
            produto=_normalizar_espacos(bruto["produto"]),
            categoria=_normalizar_espacos(bruto["categoria"]),
            quantidade=quantidade,
            preco_unitario=preco_unitario,
            regiao=_normalizar_espacos(bruto["regiao"]),
            status=status_resolvido,
        )

    def _validar_status(self, texto_status: str) -> Optional[str]:
        if self._status_customizados is not None:
            chave = _normalizar_chave_identificador(texto_status)
            return self._status_customizados.get(chave)
        resolvido = StatusVenda.resolver(texto_status)
        return resolvido.value if resolvido is not None else None


class _RastreadorLinhas:
    """Iterador auxiliar que captura as linhas brutas consumidas pelo csv.reader."""

    def __init__(self, fluxo: Iterable[str]) -> None:
        self._iterador = iter(fluxo)
        self.ultimas_linhas: list[str] = []
        self.eof: bool = False

    def __iter__(self) -> "_RastreadorLinhas":
        return self

    def __next__(self) -> str:
        try:
            linha = next(self._iterador)
        except StopIteration:
            self.eof = True
            raise
        self.ultimas_linhas.append(linha.rstrip("\r\n"))
        return linha


class LeitorCSVVendas:
    """Responsável por ler e validar registros de vendas de arquivos ou textos CSV."""

    def __init__(
        self,
        *,
        delimitador: Optional[str] = None,
        quotechar: str = '"',
        status_validos: Optional[Iterable[str]] = None,
        rejeitar_ids_duplicados: bool = False,
    ) -> None:
        if delimitador is not None and (not isinstance(delimitador, str) or len(delimitador) != 1):
            raise ValueError("O delimitador deve ser uma string de exatamente 1 caractere.")
        if not isinstance(quotechar, str) or len(quotechar) != 1:
            raise ValueError("O quotechar deve ser uma string de exatamente 1 caractere.")

        self._delimitador = delimitador
        self._quotechar = quotechar
        self._status_validos = tuple(status_validos) if status_validos is not None else None
        self._rejeitar_ids_duplicados = rejeitar_ids_duplicados

    def ler_arquivo(
        self,
        caminho: Union[str, Path],
        *,
        encoding: str = "utf-8-sig",
        ids_existentes: Optional[Iterable[str]] = None,
    ) -> ResultadoLeituraCSV:
        """Carrega registros de vendas de um arquivo CSV em disco."""
        caminho_path = Path(caminho)
        if not caminho_path.exists():
            raise FileNotFoundError(f"Arquivo CSV não encontrado: {caminho_path}")
        if not caminho_path.is_file():
            raise IsADirectoryError(f"O caminho informado não é um arquivo: {caminho_path}")

        with caminho_path.open(mode="r", encoding=encoding, newline="") as arquivo:
            return self.ler_fluxo(arquivo, ids_existentes=ids_existentes)

    def ler_texto(
        self,
        conteudo_csv: str,
        *,
        ids_existentes: Optional[Iterable[str]] = None,
    ) -> ResultadoLeituraCSV:
        """Carrega registros de vendas a partir de conteúdo textual CSV em memória."""
        if not isinstance(conteudo_csv, str):
            raise TypeError("O parâmetro 'conteudo_csv' deve ser uma string.")
        texto_limpo = conteudo_csv.lstrip("\ufeff")
        with io.StringIO(texto_limpo, newline="") as fluxo:
            return self.ler_fluxo(fluxo, ids_existentes=ids_existentes)

    def ler_fluxo(
        self,
        fluxo: TextIO,
        *,
        ids_existentes: Optional[Iterable[str]] = None,
    ) -> ResultadoLeituraCSV:
        """Lê e valida registros de vendas de qualquer fluxo textual."""
        fluxo_preparado, delim = self._preparar_fluxo_e_delimitador(fluxo)
        rastreador = _RastreadorLinhas(fluxo_preparado)
        leitor = csv.reader(rastreador, delimiter=delim, quotechar=self._quotechar)

        cabecalho: Optional[list[str]] = None
        while True:
            try:
                linha_atual = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                raise ErroCabecalhoCSV(f"Erro de sintaxe ao ler cabeçalho CSV: {exc}") from exc

            rastreador.ultimas_linhas.clear()
            if not linha_atual:
                continue
            cabecalho = linha_atual
            break

        if cabecalho is None:
            raise ErroCabecalhoCSV("Conteúdo CSV vazio: cabeçalho não encontrado.")

        indices_colunas = self._mapear_cabecalho(cabecalho)
        validador = ValidadorRegistroVenda(
            indices_colunas=indices_colunas,
            total_colunas_cabecalho=len(cabecalho),
            status_validos=self._status_validos,
            rejeitar_ids_duplicados=self._rejeitar_ids_duplicados,
            ids_existentes=ids_existentes,
        )

        registros: list[RegistroVenda] = []
        erros: list[ErroRegistro] = []
        linhas_processadas = 0

        while True:
            linha_antes = leitor.line_num
            try:
                linha_atual = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                dados_brutos = "\n".join(rastreador.ultimas_linhas)
                rastreador.ultimas_linhas.clear()
                qtd_consumidas = max(1, leitor.line_num - linha_antes)
                numero_linha = max(1, leitor.line_num - qtd_consumidas + 1)
                linhas_processadas += 1
                erros.append(
                    ErroRegistro(
                        numero_linha=numero_linha,
                        dados_brutos=dados_brutos,
                        motivo=f"Erro de sintaxe CSV: {exc}",
                    )
                )
                if rastreador.eof:
                    break
                continue

            linhas_consumidas = rastreador.ultimas_linhas
            dados_brutos = "\n".join(linhas_consumidas)
            qtd_linhas_consumidas = len(linhas_consumidas)
            rastreador.ultimas_linhas = []

            if not linha_atual:
                continue

            numero_linha = leitor.line_num - max(1, qtd_linhas_consumidas) + 1
            linhas_processadas += 1

            resultado = validador.validar_linha(
                numero_linha=numero_linha,
                linha=linha_atual,
                dados_brutos=dados_brutos,
            )
            if isinstance(resultado, RegistroVenda):
                registros.append(resultado)
            else:
                erros.append(resultado)

        return ResultadoLeituraCSV(
            registros=tuple(registros),
            erros=tuple(erros),
            linhas_processadas=linhas_processadas,
            ids_validos=frozenset(validador.ids_vistos),
        )

    def _preparar_fluxo_e_delimitador(
        self,
        fluxo: TextIO,
    ) -> tuple[Iterable[str], str]:
        iterador = iter(fluxo)
        linhas_iniciais: list[str] = []
        primeira_nao_vazia: Optional[str] = None

        for linha in iterador:
            linhas_iniciais.append(linha)
            if linha.strip("\r\n\t \ufeff"):
                primeira_nao_vazia = linha
                break

        if primeira_nao_vazia is None:
            raise ErroCabecalhoCSV("Conteúdo CSV vazio: cabeçalho não encontrado.")

        delim = (
            self._delimitador
            if self._delimitador is not None
            else self._detectar_delimitador(primeira_nao_vazia)
        )
        return itertools.chain(linhas_iniciais, iterador), delim

    @staticmethod
    def _detectar_delimitador(linha_cabecalho: str) -> str:
        candidatos = (",", ";", "\t", "|")
        contagens = {sep: linha_cabecalho.count(sep) for sep in candidatos}
        melhor = max(candidatos, key=lambda sep: contagens[sep])
        return melhor if contagens[melhor] > 0 else ","

    @staticmethod
    def _mapear_cabecalho(cabecalho_bruto: Sequence[str]) -> dict[str, int]:
        indices: dict[str, int] = {}
        for idx, coluna in enumerate(cabecalho_bruto):
            chave = _normalizar_chave_identificador(coluna)
            campo = _MAPA_ALIASES_CABECALHO.get(chave)
            if campo is None:
                continue
            if campo in indices:
                raise ErroCabecalhoCSV(
                    f"Coluna duplicada no cabeçalho para o campo '{campo}': '{coluna}'."
                )
            indices[campo] = idx

        faltantes = [campo for campo in CAMPOS_OBRIGATORIOS if campo not in indices]
        if faltantes:
            raise ErroCabecalhoCSV(
                "Cabeçalho CSV inválido. Coluna(s) obrigatória(s) ausente(s): "
                + ", ".join(faltantes)
                + "."
            )
        return indices


class _AcumuladorGrupo:
    """Acumulador interno de métricas por dimensão de agrupamento."""

    __slots__ = ("nome", "receita", "quantidade", "numero_transacoes")

    def __init__(self, nome: str) -> None:
        self.nome = nome
        self.receita = Decimal("0.00")
        self.quantidade = 0
        self.numero_transacoes = 0

    def adicionar(self, receita: Decimal, quantidade: int) -> None:
        self.receita += receita
        self.quantidade += quantidade
        self.numero_transacoes += 1


class AgregadorMetricasVendas:
    """Executa agregações e rankings sobre coleções de RegistroVenda."""

    @staticmethod
    def calcular_metricas(registros: Sequence[RegistroVenda]) -> MetricasGerais:
        """Calcula métricas consolidadas sobre a sequência fornecida."""
        receita_total = sum(
            (reg.valor_total for reg in registros),
            Decimal("0.00"),
        )
        quantidade_total = sum(reg.quantidade for reg in registros)
        num_transacoes = len(registros)
        ticket_medio = (
            receita_total / Decimal(num_transacoes)
            if num_transacoes > 0
            else Decimal("0.00")
        )
        return MetricasGerais(
            receita_total=receita_total,
            quantidade_total_itens=quantidade_total,
            numero_transacoes_validas=num_transacoes,
            ticket_medio=ticket_medio,
        )

    @classmethod
    def agregar_por_atributo(
        cls,
        registros: Sequence[RegistroVenda],
        atributo: str,
    ) -> dict[str, AgregacaoGrupo]:
        """Agrega receita, quantidade e transações por um atributo do registro."""
        grupos, receita_total = cls._acumular_por_atributo(registros, atributo)
        ordenados = sorted(
            grupos.values(),
            key=lambda g: (-g.receita, -g.quantidade, g.nome.casefold()),
        )
        return {
            grupo.nome: AgregacaoGrupo(
                nome=grupo.nome,
                receita=grupo.receita,
                quantidade=grupo.quantidade,
                numero_transacoes=grupo.numero_transacoes,
                participacao_receita_percentual=_arredondar_percentual(
                    grupo.receita, receita_total
                ),
            )
            for grupo in ordenados
        }

    @classmethod
    def gerar_ranking_produtos(
        cls,
        registros: Sequence[RegistroVenda],
        *,
        top_n: int = 5,
        criterio: Union[CriterioRanking, str] = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Gera ranking top-N de produtos por receita ou quantidade."""
        if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1:
            raise ValueError("O parâmetro 'top_n' deve ser um inteiro >= 1.")

        criterio_enum = CriterioRanking.resolver(criterio)
        if criterio_enum == CriterioRanking.AMBOS:
            raise ValueError(
                "Para ranking único utilize 'receita' ou 'quantidade'."
            )

        grupos, _ = cls._acumular_por_atributo(registros, "produto")
        if criterio_enum == CriterioRanking.RECEITA:
            chave_ordenacao = lambda g: (-g.receita, -g.quantidade, g.nome.casefold())
        else:
            chave_ordenacao = lambda g: (-g.quantidade, -g.receita, g.nome.casefold())

        ordenados = sorted(grupos.values(), key=chave_ordenacao)[:top_n]
        return [
            ItemRankingProduto(
                posicao=idx,
                produto=grupo.nome,
                quantidade=grupo.quantidade,
                receita=grupo.receita,
                numero_transacoes=grupo.numero_transacoes,
            )
            for idx, grupo in enumerate(ordenados, start=1)
        ]

    @staticmethod
    def _acumular_por_atributo(
        registros: Sequence[RegistroVenda],
        atributo: str,
    ) -> tuple[dict[str, _AcumuladorGrupo], Decimal]:
        grupos: dict[str, _AcumuladorGrupo] = {}
        receita_total = Decimal("0.00")

        for reg in registros:
            nome = str(getattr(reg, atributo))
            chave = _normalizar_chave_texto(nome)
            acumulador = grupos.get(chave)
            if acumulador is None:
                acumulador = _AcumuladorGrupo(nome)
                grupos[chave] = acumulador
            receita_reg = reg.valor_total
            acumulador.adicionar(receita_reg, reg.quantidade)
            receita_total += receita_reg

        return grupos, receita_total


class AnalisadorVendas:
    """Fachada principal para carga, filtragem, agregação e geração de relatórios."""

    def __init__(
        self,
        *,
        delimitador: Optional[str] = None,
        quotechar: str = '"',
        status_validos: Optional[Iterable[str]] = None,
        rejeitar_ids_duplicados: bool = False,
    ) -> None:
        self._status_validos_customizados = (
            tuple(status_validos) if status_validos is not None else None
        )
        self._leitor = LeitorCSVVendas(
            delimitador=delimitador,
            quotechar=quotechar,
            status_validos=self._status_validos_customizados,
            rejeitar_ids_duplicados=rejeitar_ids_duplicados,
        )
        self._registros: list[RegistroVenda] = []
        self._erros: list[ErroRegistro] = []
        self._linhas_processadas: int = 0
        self._ids_vistos: set[str] = set()

    @classmethod
    def de_arquivo(
        cls,
        caminho: Union[str, Path],
        *,
        encoding: str = "utf-8-sig",
        delimitador: Optional[str] = None,
        quotechar: str = '"',
        status_validos: Optional[Iterable[str]] = None,
        rejeitar_ids_duplicados: bool = False,
    ) -> "AnalisadorVendas":
        """Cria um analisador já populado a partir de um arquivo CSV em disco."""
        instancia = cls(
            delimitador=delimitador,
            quotechar=quotechar,
            status_validos=status_validos,
            rejeitar_ids_duplicados=rejeitar_ids_duplicados,
        )
        instancia.carregar_arquivo(caminho, encoding=encoding)
        return instancia

    @classmethod
    def de_texto(
        cls,
        conteudo_csv: str,
        *,
        delimitador: Optional[str] = None,
        quotechar: str = '"',
        status_validos: Optional[Iterable[str]] = None,
        rejeitar_ids_duplicados: bool = False,
    ) -> "AnalisadorVendas":
        """Cria um analisador já populado a partir de texto CSV em memória."""
        instancia = cls(
            delimitador=delimitador,
            quotechar=quotechar,
            status_validos=status_validos,
            rejeitar_ids_duplicados=rejeitar_ids_duplicados,
        )
        instancia.carregar_texto(conteudo_csv)
        return instancia

    @property
    def registros_validos(self) -> tuple[RegistroVenda, ...]:
        """Retorna cópia imutável dos registros válidos carregados."""
        return tuple(self._registros)

    @property
    def erros(self) -> tuple[ErroRegistro, ...]:
        """Retorna cópia imutável dos erros registrados durante a carga."""
        return tuple(self._erros)

    @property
    def linhas_processadas(self) -> int:
        """Retorna o total de linhas de dados processadas."""
        return self._linhas_processadas

    @property
    def qualidade_dados(self) -> ResumoQualidadeDados:
        """Retorna o sumário da qualidade dos dados carregados."""
        return ResumoQualidadeDados(
            linhas_processadas=self._linhas_processadas,
            linhas_validas=len(self._registros),
            linhas_invalidas=len(self._erros),
            erros=tuple(self._erros),
        )

    def carregar_arquivo(
        self,
        caminho: Union[str, Path],
        *,
        encoding: str = "utf-8-sig",
        acumular: bool = False,
    ) -> ResumoQualidadeDados:
        """Carrega dados CSV a partir de arquivo em disco."""
        ids_existentes = set(self._ids_vistos) if acumular else set()
        resultado = self._leitor.ler_arquivo(
            caminho,
            encoding=encoding,
            ids_existentes=ids_existentes,
        )
        self._aplicar_resultado_leitura(resultado, acumular=acumular)
        return self.qualidade_dados

    def carregar_texto(
        self,
        conteudo_csv: str,
        *,
        acumular: bool = False,
    ) -> ResumoQualidadeDados:
        """Carrega dados CSV a partir de string em memória."""
        ids_existentes = set(self._ids_vistos) if acumular else set()
        resultado = self._leitor.ler_texto(
            conteudo_csv,
            ids_existentes=ids_existentes,
        )
        self._aplicar_resultado_leitura(resultado, acumular=acumular)
        return self.qualidade_dados

    def _aplicar_resultado_leitura(
        self,
        resultado: ResultadoLeituraCSV,
        *,
        acumular: bool,
    ) -> None:
        if not acumular:
            self._registros.clear()
            self._erros.clear()
            self._linhas_processadas = 0
            self._ids_vistos.clear()

        self._registros.extend(resultado.registros)
        self._erros.extend(resultado.erros)
        self._linhas_processadas += resultado.linhas_processadas
        self._ids_vistos.update(resultado.ids_validos)

    def filtrar(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[Union[str, Iterable[str]]] = None,
        regiao: Optional[Union[str, Iterable[str]]] = None,
        status: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]] = None,
        *,
        filtro: Optional[FiltroVendas] = None,
    ) -> list[RegistroVenda]:
        """Filtra os registros válidos por período, categoria, região e/ou status."""
        filtro_efetivo = self._resolver_filtro(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
            filtro=filtro,
        )
        usar_aliases_padrao = self._status_validos_customizados is None
        return [
            reg
            for reg in self._registros
            if filtro_efetivo.corresponde(
                reg, usar_aliases_status_padrao=usar_aliases_padrao
            )
        ]

    def calcular_metricas(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
    ) -> MetricasGerais:
        """Calcula métricas consolidadas sobre os registros informados (ou todos válidos)."""
        alvo = self._registros if registros is None else registros
        return AgregadorMetricasVendas.calcular_metricas(alvo)

    def agregar_por_categoria(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
    ) -> dict[str, AgregacaoGrupo]:
        """Agrega receita e quantidade vendida por categoria."""
        alvo = self._registros if registros is None else registros
        return AgregadorMetricasVendas.agregar_por_atributo(alvo, "categoria")

    def agregar_por_regiao(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
    ) -> dict[str, AgregacaoGrupo]:
        """Agrega receita e quantidade vendida por região."""
        alvo = self._registros if registros is None else registros
        return AgregadorMetricasVendas.agregar_por_atributo(alvo, "regiao")

    def obter_ranking_produtos(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
        *,
        top_n: int = 5,
        criterio: Union[CriterioRanking, str] = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Retorna o ranking top-N dos produtos mais vendidos por receita ou quantidade."""
        alvo = self._registros if registros is None else registros
        return AgregadorMetricasVendas.gerar_ranking_produtos(
            alvo, top_n=top_n, criterio=criterio
        )

    def gerar_relatorio(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[Union[str, Iterable[str]]] = None,
        regiao: Optional[Union[str, Iterable[str]]] = None,
        status: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]] = None,
        *,
        filtro: Optional[FiltroVendas] = None,
        top_n: int = 5,
        criterio_ranking: Union[CriterioRanking, str] = CriterioRanking.AMBOS,
    ) -> RelatorioVendas:
        """Gera relatório estruturado completo com métricas, agregações e qualidade."""
        if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1:
            raise ValueError("O parâmetro 'top_n' deve ser um inteiro >= 1.")

        criterio_enum = CriterioRanking.resolver(criterio_ranking)
        filtro_efetivo = self._resolver_filtro(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
            filtro=filtro,
        )
        usar_aliases_padrao = self._status_validos_customizados is None
        filtrados = [
            reg
            for reg in self._registros
            if filtro_efetivo.corresponde(
                reg, usar_aliases_status_padrao=usar_aliases_padrao
            )
        ]

        primeira_tx: Optional[str] = None
        ultima_tx: Optional[str] = None
        if filtrados:
            primeira_dt = min(
                (reg.data_hora for reg in filtrados),
                key=_chave_ordenacao_datetime,
            )
            ultima_dt = max(
                (reg.data_hora for reg in filtrados),
                key=_chave_ordenacao_datetime,
            )
            primeira_tx = primeira_dt.isoformat()
            ultima_tx = ultima_dt.isoformat()

        resumo_filtros = filtro_efetivo.resumo_filtros()
        periodo = PeriodoAnalisado(
            filtro_data_inicio=resumo_filtros["data_inicio"],
            filtro_data_fim=resumo_filtros["data_fim"],
            data_primeira_transacao=primeira_tx,
            data_ultima_transacao=ultima_tx,
            filtros_aplicados=resumo_filtros,
        )

        ranking_receita: Optional[tuple[ItemRankingProduto, ...]] = None
        if criterio_enum in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            ranking_receita = tuple(
                AgregadorMetricasVendas.gerar_ranking_produtos(
                    filtrados, top_n=top_n, criterio=CriterioRanking.RECEITA
                )
            )

        ranking_quantidade: Optional[tuple[ItemRankingProduto, ...]] = None
        if criterio_enum in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            ranking_quantidade = tuple(
                AgregadorMetricasVendas.gerar_ranking_produtos(
                    filtrados, top_n=top_n, criterio=CriterioRanking.QUANTIDADE
                )
            )

        return RelatorioVendas(
            periodo_analisado=periodo,
            metricas_gerais=AgregadorMetricasVendas.calcular_metricas(filtrados),
            por_categoria=AgregadorMetricasVendas.agregar_por_atributo(
                filtrados, "categoria"
            ),
            por_regiao=AgregadorMetricasVendas.agregar_por_atributo(
                filtrados, "regiao"
            ),
            criterio_ranking=criterio_enum,
            top_n=top_n,
            ranking_por_receita=ranking_receita,
            ranking_por_quantidade=ranking_quantidade,
            qualidade_dados=self.qualidade_dados,
        )

    @staticmethod
    def _resolver_filtro(
        *,
        data_inicio: Optional[Union[datetime, date, str]],
        data_fim: Optional[Union[datetime, date, str]],
        categoria: Optional[Union[str, Iterable[str]]],
        regiao: Optional[Union[str, Iterable[str]]],
        status: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]],
        filtro: Optional[FiltroVendas],
    ) -> FiltroVendas:
        if filtro is not None:
            if any(
                arg is not None
                for arg in (data_inicio, data_fim, categoria, regiao, status)
            ):
                raise ValueError(
                    "Informe 'filtro' ou os parâmetros individuais de filtragem, não ambos."
                )
            return filtro
        return FiltroVendas(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )


if __name__ == "__main__":
    csv_exemplo = """id_transacao,data_hora,produto,categoria,quantidade,preco_unitario,regiao,status
TX001,2026-01-05 10:15:00,Notebook Pro,Eletrônicos,1,4500.00,Sudeste,concluida
TX002,2026-01-08 14:30:00,Mouse Sem Fio,Periféricos,3,120.00,Sul,concluída
TX003,2026-01-12 09:00:00,Teclado Mecânico,Periféricos,2,350.00,Sudeste,aprovada
TX004,data-invalida,Monitor 27,Eletrônicos,1,1800.00,Nordeste,concluida
TX005,2026-01-15 16:45:00,Cadeira Gamer,Móveis,-2,1200.00,Sudeste,concluida
TX006,2026-01-18 11:20:00,,Eletrônicos,1,900.00,Norte,pendente
TX007,2026-01-20 18:10:00,Headset USB,Periféricos,4,abc,Centro-Oeste,concluida
TX008,2026-01-22 12:00:00,Webcam HD,Periféricos,2,250.00,Sul
TX009,2026-01-25 15:05:00,SSD 1TB,Armazenamento,5,400.00,Sudeste,status_desconhecido
TX010,2026-02-02 08:30:00,Notebook Pro,Eletrônicos,1,4500.00,Nordeste,concluida
TX011,2026-01-28 19:00:00,Mouse Sem Fio,Periféricos,2,120.00,Sudeste,cancelada,extra
"""

    analisador = AnalisadorVendas.de_texto(csv_exemplo)
    relatorio = analisador.gerar_relatorio(
        data_inicio="2026-01-01",
        data_fim="2026-01-31",
        top_n=3,
        criterio_ranking=CriterioRanking.AMBOS,
    )
    print(relatorio.para_texto())
    print("\nJSON Estruturado:")
    print(relatorio.para_json())
