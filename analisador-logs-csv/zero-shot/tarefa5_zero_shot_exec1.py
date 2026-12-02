"""Sistema orientado a objetos de análise de logs/vendas em formato CSV.

Implementa leitura resiliente (em disco ou em memória), validação detalhada de
registros, filtragem por período e atributos, agregação de métricas, ranking de
produtos e geração de relatórios em dicionário/JSON e texto legível, utilizando
exclusivamente a biblioteca padrão do Python 3.
"""

from __future__ import annotations

import csv
import io
import json
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence, TextIO


# ---------------------------------------------------------------------------
# Exceções de domínio
# ---------------------------------------------------------------------------


class ErroAnalisadorCSV(Exception):
    """Exceção base para erros do analisador de vendas CSV."""


class ErroEsquemaCSV(ErroAnalisadorCSV, ValueError):
    """Erro lançado quando o cabeçalho do CSV é inválido ou incompleto."""


# ---------------------------------------------------------------------------
# Funções auxiliares de normalização, data e formatação
# ---------------------------------------------------------------------------


def _normalizar_texto_chave(texto: str) -> str:
    """Normaliza um texto para comparação (sem acentos, espaços extras e casefold)."""
    limpo = " ".join(texto.strip().split())
    decomposto = unicodedata.normalize("NFKD", limpo)
    sem_acentos = "".join(ch for ch in decomposto if not unicodedata.combining(ch))
    return sem_acentos.casefold()


def _normalizar_nome_coluna(nome: str) -> str:
    """Normaliza o nome de uma coluna de cabeçalho CSV."""
    sem_bom = nome.removeprefix("\ufeff")
    base = _normalizar_texto_chave(sem_bom)
    for separador in ("/", "-", " "):
        base = base.replace(separador, "_")
    partes = [p for p in base.split("_") if p]
    return "_".join(partes)


def _quantizar_moeda(valor: Decimal) -> Decimal:
    """Arredonda um valor Decimal para 2 casas decimais (ROUND_HALF_UP)."""
    return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _decimal_para_float(valor: Decimal) -> float:
    """Converte um valor Decimal arredondado em float para serialização JSON."""
    return float(_quantizar_moeda(valor))


def _formatar_moeda_br(valor: Decimal) -> str:
    """Formata um valor Decimal no padrão monetário brasileiro."""
    arredondado = _quantizar_moeda(valor)
    texto_us = f"{arredondado:,.2f}"
    texto_br = texto_us.replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {texto_br}"


def _formatar_percentual_br(valor: Decimal | float) -> str:
    """Formata um percentual com duas casas decimais."""
    dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    return f"{_quantizar_moeda(dec):.2f}%".replace(".", ",")


def _comparar_datetimes(dt1: datetime, dt2: datetime) -> int:
    """Compara dois datetimes com segurança mesmo se um for naive e outro aware."""
    if (dt1.tzinfo is None) == (dt2.tzinfo is None):
        if dt1 < dt2:
            return -1
        if dt1 > dt2:
            return 1
        return 0
    n1 = dt1.replace(tzinfo=None)
    n2 = dt2.replace(tzinfo=None)
    if n1 < n2:
        return -1
    if n1 > n2:
        return 1
    return 0


def _chave_ordenacao_datetime(dt: datetime) -> datetime:
    """Gera chave naive em UTC para ordenação consistente de datetimes mistos."""
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _sanitizar_texto_impressao(texto: str) -> str:
    """Torna caracteres de controle visíveis em saídas textuais."""
    return texto.replace("\x00", "\\x00").replace("\r", "\\r").replace("\n", "\\n")


# ---------------------------------------------------------------------------
# Enums de domínio
# ---------------------------------------------------------------------------


class StatusVenda(str, Enum):
    """Status válidos reconhecidos para transações de venda."""

    CONCLUIDA = "concluida"
    APROVADA = "aprovada"
    PAGA = "paga"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    REEMBOLSADA = "reembolsada"

    @classmethod
    def normalizar(cls, valor: str | StatusVenda) -> StatusVenda:
        """Converte uma string ou enum para o StatusVenda correspondente."""
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str):
            raise ValueError(f"Status inválido: {valor!r}")
        chave = _normalizar_texto_chave(valor).replace(" ", "_")
        if chave in _ALIASES_STATUS:
            return _ALIASES_STATUS[chave]
        raise ValueError(f"Status desconhecido: '{valor.strip()}'")


_ALIASES_STATUS: dict[str, StatusVenda] = {
    "concluida": StatusVenda.CONCLUIDA,
    "concluido": StatusVenda.CONCLUIDA,
    "completed": StatusVenda.CONCLUIDA,
    "finalizada": StatusVenda.CONCLUIDA,
    "finalizado": StatusVenda.CONCLUIDA,
    "aprovada": StatusVenda.APROVADA,
    "aprovado": StatusVenda.APROVADA,
    "approved": StatusVenda.APROVADA,
    "paga": StatusVenda.PAGA,
    "pago": StatusVenda.PAGA,
    "paid": StatusVenda.PAGA,
    "pendente": StatusVenda.PENDENTE,
    "pending": StatusVenda.PENDENTE,
    "aguardando": StatusVenda.PENDENTE,
    "processando": StatusVenda.PENDENTE,
    "em_processamento": StatusVenda.PENDENTE,
    "cancelada": StatusVenda.CANCELADA,
    "cancelado": StatusVenda.CANCELADA,
    "canceled": StatusVenda.CANCELADA,
    "cancelled": StatusVenda.CANCELADA,
    "reembolsada": StatusVenda.REEMBOLSADA,
    "reembolsado": StatusVenda.REEMBOLSADA,
    "estornada": StatusVenda.REEMBOLSADA,
    "estornado": StatusVenda.REEMBOLSADA,
    "refunded": StatusVenda.REEMBOLSADA,
}


class CriterioRanking(str, Enum):
    """Critério de ordenação para o ranking de produtos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"
    AMBOS = "ambos"

    @classmethod
    def normalizar(cls, valor: str | CriterioRanking) -> CriterioRanking:
        """Converte string ou enum para CriterioRanking."""
        if isinstance(valor, cls):
            return valor
        if isinstance(valor, str):
            chave = _normalizar_texto_chave(valor)
            for membro in cls:
                if chave == membro.value:
                    return membro
        raise ValueError(
            f"Critério de ranking inválido: {valor!r}. "
            "Use 'receita', 'quantidade' ou 'ambos'."
        )


# ---------------------------------------------------------------------------
# Modelos de dados
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RegistroVenda:
    """Representa um registro válido de transação de venda."""

    id_transacao: str
    data_hora: datetime
    produto: str
    categoria: str
    quantidade: int
    preco_unitario: Decimal
    regiao: str
    status: StatusVenda | str

    @property
    def valor_total(self) -> Decimal:
        """Receita gerada pela transação (quantidade * preço unitário)."""
        return self.preco_unitario * self.quantidade

    @property
    def status_texto(self) -> str:
        """Retorna a representação textual do status."""
        return self.status.value if isinstance(self.status, Enum) else str(self.status)

    def para_dict(self) -> dict[str, Any]:
        """Serializa o registro para dicionário compatível com JSON."""
        return {
            "id_transacao": self.id_transacao,
            "data_hora": self.data_hora.isoformat(),
            "produto": self.produto,
            "categoria": self.categoria,
            "quantidade": self.quantidade,
            "preco_unitario": _decimal_para_float(self.preco_unitario),
            "valor_total": _decimal_para_float(self.valor_total),
            "regiao": self.regiao,
            "status": self.status_texto,
        }


@dataclass(frozen=True)
class ErroLeituraCSV:
    """Registra uma linha rejeitada durante a leitura/validação do CSV."""

    numero_linha: int
    dados_brutos: str
    motivo: str

    def para_dict(self) -> dict[str, Any]:
        """Serializa o erro para dicionário."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class SumarioQualidadeDados:
    """Consolida estatísticas de qualidade dos dados processados no CSV."""

    total_linhas_processadas: int
    total_linhas_validas: int
    total_linhas_invalidas: int
    erros: tuple[ErroLeituraCSV, ...] = ()

    @property
    def taxa_validade_percentual(self) -> float:
        """Percentual de linhas válidas sobre o total processado."""
        if self.total_linhas_processadas == 0:
            return 0.0
        return round((self.total_linhas_validas / self.total_linhas_processadas) * 100, 2)

    def para_dict(self) -> dict[str, Any]:
        """Serializa o sumário de qualidade para dicionário."""
        return {
            "total_linhas_processadas": self.total_linhas_processadas,
            "total_linhas_validas": self.total_linhas_validas,
            "total_linhas_invalidas": self.total_linhas_invalidas,
            "taxa_validade_percentual": self.taxa_validade_percentual,
            "erros": [erro.para_dict() for erro in self.erros],
        }


@dataclass(frozen=True)
class ResultadoCarregamento:
    """Resultado completo do carregamento de uma fonte CSV."""

    registros: tuple[RegistroVenda, ...]
    qualidade: SumarioQualidadeDados

    @property
    def erros(self) -> tuple[ErroLeituraCSV, ...]:
        """Atalho para a lista de erros do carregamento."""
        return self.qualidade.erros

    @property
    def total_linhas_processadas(self) -> int:
        """Atalho para o total de linhas de dados lidas."""
        return self.qualidade.total_linhas_processadas

    @property
    def total_validas(self) -> int:
        """Atalho para o total de registros válidos."""
        return self.qualidade.total_linhas_validas

    @property
    def total_invalidas(self) -> int:
        """Atalho para o total de linhas rejeitadas."""
        return self.qualidade.total_linhas_invalidas


@dataclass(frozen=True)
class FiltroVendas:
    """Critérios opcionais para filtragem de registros de venda."""

    data_inicio: datetime | date | str | None = None
    data_fim: datetime | date | str | None = None
    categoria: str | Iterable[str] | None = None
    regiao: str | Iterable[str] | None = None
    status: StatusVenda | str | Iterable[StatusVenda | str] | None = None


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Metadados sobre o período e filtros aplicados na análise."""

    filtro_data_inicio: str | None
    filtro_data_fim: str | None
    data_inicial_observada: str | None
    data_final_observada: str | None
    filtros_aplicados: dict[str, Any] = field(default_factory=dict)

    def para_dict(self) -> dict[str, Any]:
        """Serializa informações de período e filtros para dicionário."""
        return {
            "filtro_data_inicio": self.filtro_data_inicio,
            "filtro_data_fim": self.filtro_data_fim,
            "data_inicial_observada": self.data_inicial_observada,
            "data_final_observada": self.data_final_observada,
            "filtros_aplicados": dict(self.filtros_aplicados),
        }


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas financeiras e operacionais consolidadas sobre dados filtrados."""

    receita_total: Decimal
    quantidade_total_itens: int
    numero_transacoes_validas: int
    ticket_medio: Decimal

    def para_dict(self) -> dict[str, Any]:
        """Serializa as métricas gerais para dicionário."""
        return {
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total_itens": self.quantidade_total_itens,
            "numero_transacoes_validas": self.numero_transacoes_validas,
            "ticket_medio": _decimal_para_float(self.ticket_medio),
        }


@dataclass(frozen=True)
class AgregacaoDimensao:
    """Métricas agregadas por uma dimensão (categoria ou região)."""

    nome: str
    receita_total: Decimal
    quantidade_total: int
    numero_transacoes: int
    ticket_medio: Decimal
    participacao_receita_percentual: Decimal

    def para_dict(self) -> dict[str, Any]:
        """Serializa a agregação da dimensão para dicionário."""
        return {
            "nome": self.nome,
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total": self.quantidade_total,
            "numero_transacoes": self.numero_transacoes,
            "ticket_medio": _decimal_para_float(self.ticket_medio),
            "participacao_receita_percentual": _decimal_para_float(
                self.participacao_receita_percentual
            ),
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Entrada individual no ranking dos produtos mais vendidos."""

    posicao: int
    produto: str
    receita_total: Decimal
    quantidade_total: int
    numero_transacoes: int
    preco_medio_unitario: Decimal

    def para_dict(self) -> dict[str, Any]:
        """Serializa o item de ranking para dicionário."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total": self.quantidade_total,
            "numero_transacoes": self.numero_transacoes,
            "preco_medio_unitario": _decimal_para_float(self.preco_medio_unitario),
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado completo com métricas, rankings e qualidade dos dados."""

    periodo: PeriodoAnalisado
    metricas_gerais: MetricasGerais
    por_categoria: tuple[AgregacaoDimensao, ...]
    por_regiao: tuple[AgregacaoDimensao, ...]
    ranking_produtos_por_receita: tuple[ItemRankingProduto, ...]
    ranking_produtos_por_quantidade: tuple[ItemRankingProduto, ...]
    criterio_ranking: CriterioRanking
    top_n: int
    qualidade_dados: SumarioQualidadeDados

    def para_dict(self) -> dict[str, Any]:
        """Retorna a representação estruturada do relatório em dicionário."""
        ranking_dict: dict[str, Any] = {
            "top_n": self.top_n,
            "criterio": self.criterio_ranking.value,
        }
        if self.criterio_ranking in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            ranking_dict["por_receita"] = [
                item.para_dict() for item in self.ranking_produtos_por_receita
            ]
        if self.criterio_ranking in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            ranking_dict["por_quantidade"] = [
                item.para_dict() for item in self.ranking_produtos_por_quantidade
            ]

        return {
            "periodo_analisado": self.periodo.para_dict(),
            "metricas_gerais": self.metricas_gerais.para_dict(),
            "detalhamento_por_categoria": [
                item.para_dict() for item in self.por_categoria
            ],
            "detalhamento_por_regiao": [
                item.para_dict() for item in self.por_regiao
            ],
            "ranking_produtos": ranking_dict,
            "qualidade_dados": self.qualidade_dados.para_dict(),
        }

    def para_json(self, indent: int = 2, ensure_ascii: bool = False) -> str:
        """Retorna o relatório serializado em JSON."""
        return json.dumps(self.para_dict(), indent=indent, ensure_ascii=ensure_ascii)

    def para_texto(self) -> str:
        """Retorna a representação textual formatada e legível do relatório."""
        linhas: list[str] = []
        largura_banner = 72
        linhas.append("=" * largura_banner)
        linhas.append("RELATÓRIO DE ANÁLISE DE VENDAS (CSV)")
        linhas.append("=" * largura_banner)

        # 1. Período e filtros
        linhas.append("")
        linhas.append("1. PERÍODO ANALISADO E FILTROS")
        linhas.append("-" * largura_banner)
        linhas.append(
            f"Data início (filtro): {self.periodo.filtro_data_inicio or 'Não especificada'}"
        )
        linhas.append(
            f"Data fim (filtro)   : {self.periodo.filtro_data_fim or 'Não especificada'}"
        )
        if self.periodo.data_inicial_observada and self.periodo.data_final_observada:
            linhas.append(
                "Período observado   : "
                f"{self.periodo.data_inicial_observada} até {self.periodo.data_final_observada}"
            )
        else:
            linhas.append("Período observado   : Sem registros no escopo analisado")

        if self.periodo.filtros_aplicados:
            for chave, valor in self.periodo.filtros_aplicados.items():
                valor_fmt = ", ".join(valor) if isinstance(valor, list) else str(valor)
                linhas.append(f"Filtro {chave:<13}: {valor_fmt}")

        # 2. Métricas gerais
        linhas.append("")
        linhas.append("2. MÉTRICAS GERAIS")
        linhas.append("-" * largura_banner)
        linhas.append(
            f"Transações válidas  : {self.metricas_gerais.numero_transacoes_validas}"
        )
        linhas.append(
            f"Itens vendidos      : {self.metricas_gerais.quantidade_total_itens}"
        )
        linhas.append(
            f"Receita total       : {_formatar_moeda_br(self.metricas_gerais.receita_total)}"
        )
        linhas.append(
            f"Ticket médio        : {_formatar_moeda_br(self.metricas_gerais.ticket_medio)}"
        )

        # 3. Detalhamento por categoria
        linhas.append("")
        linhas.append("3. DETALHAMENTO POR CATEGORIA")
        linhas.append("-" * largura_banner)
        linhas.extend(self._formatar_tabela_dimensao("Categoria", self.por_categoria))

        # 4. Detalhamento por região
        linhas.append("")
        linhas.append("4. DETALHAMENTO POR REGIÃO")
        linhas.append("-" * largura_banner)
        linhas.extend(self._formatar_tabela_dimensao("Região", self.por_regiao))

        # 5. Ranking de produtos
        linhas.append("")
        linhas.append(f"5. RANKING DE PRODUTOS (TOP-{self.top_n})")
        linhas.append("-" * largura_banner)
        if self.criterio_ranking in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            linhas.append("Por Receita:")
            linhas.extend(self._formatar_tabela_ranking(self.ranking_produtos_por_receita))
        if self.criterio_ranking == CriterioRanking.AMBOS:
            linhas.append("")
        if self.criterio_ranking in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            linhas.append("Por Quantidade Vendida:")
            linhas.extend(
                self._formatar_tabela_ranking(self.ranking_produtos_por_quantidade)
            )

        # 6. Qualidade dos dados
        linhas.append("")
        linhas.append("6. QUALIDADE DOS DADOS (LEITURA CSV)")
        linhas.append("-" * largura_banner)
        q = self.qualidade_dados
        linhas.append(f"Linhas processadas  : {q.total_linhas_processadas}")
        linhas.append(f"Linhas válidas      : {q.total_linhas_validas}")
        linhas.append(f"Linhas inválidas    : {q.total_linhas_invalidas}")
        linhas.append(
            f"Taxa de aproveit.   : {_formatar_percentual_br(q.taxa_validade_percentual)}"
        )
        if q.erros:
            linhas.append("")
            linhas.append("Detalhamento dos erros:")
            for erro in q.erros:
                bruto_limpo = _sanitizar_texto_impressao(erro.dados_brutos)
                linhas.append(
                    f"  - Linha {erro.numero_linha}: {erro.motivo} | Bruto: {bruto_limpo}"
                )
        else:
            linhas.append("Detalhamento dos erros: Nenhum erro encontrado.")

        linhas.append("=" * largura_banner)
        return "\n".join(linhas)

    @staticmethod
    def _renderizar_tabela(
        cabecalhos: Sequence[str],
        linhas: Sequence[Sequence[str]],
        alinhar_direita: set[int],
    ) -> list[str]:
        """Renderiza uma tabela de texto com largura dinâmica de colunas."""
        larguras = [len(c) for c in cabecalhos]
        for linha in linhas:
            for idx, celula in enumerate(linha):
                larguras[idx] = max(larguras[idx], len(celula))

        def formatar_linha(valores: Sequence[str]) -> str:
            partes = [
                v.rjust(larguras[i]) if i in alinhar_direita else v.ljust(larguras[i])
                for i, v in enumerate(valores)
            ]
            return " | ".join(partes)

        separador = "-+-".join("-" * w for w in larguras)
        saida = [formatar_linha(cabecalhos), separador]
        saida.extend(formatar_linha(linha) for linha in linhas)
        return saida

    def _formatar_tabela_dimensao(
        self, titulo_dimensao: str, itens: Sequence[AgregacaoDimensao]
    ) -> list[str]:
        if not itens:
            return ["Nenhum registro encontrado."]
        cabecalhos = [
            titulo_dimensao,
            "Transações",
            "Qtd. Itens",
            "Receita",
            "Ticket Médio",
            "Part. (%)",
        ]
        linhas = [
            [
                item.nome,
                str(item.numero_transacoes),
                str(item.quantidade_total),
                _formatar_moeda_br(item.receita_total),
                _formatar_moeda_br(item.ticket_medio),
                _formatar_percentual_br(item.participacao_receita_percentual),
            ]
            for item in itens
        ]
        return self._renderizar_tabela(cabecalhos, linhas, {1, 2, 3, 4, 5})

    def _formatar_tabela_ranking(
        self, itens: Sequence[ItemRankingProduto]
    ) -> list[str]:
        if not itens:
            return ["  Nenhum produto encontrado."]
        cabecalhos = [
            "#",
            "Produto",
            "Qtd. Itens",
            "Receita",
            "Transações",
            "Preço Médio",
        ]
        linhas = [
            [
                str(item.posicao),
                item.produto,
                str(item.quantidade_total),
                _formatar_moeda_br(item.receita_total),
                str(item.numero_transacoes),
                _formatar_moeda_br(item.preco_medio_unitario),
            ]
            for item in itens
        ]
        return [f"  {linha}" for linha in self._renderizar_tabela(cabecalhos, linhas, {0, 2, 3, 4, 5})]

    def __str__(self) -> str:
        return self.para_texto()


# ---------------------------------------------------------------------------
# Validação e leitura resiliente de CSV
# ---------------------------------------------------------------------------


class ValidadorRegistroVenda:
    """Valida e converte linhas brutas de CSV em instâncias de RegistroVenda."""

    _FORMATOS_DATA_HORA: tuple[tuple[str, bool], ...] = (
        ("%Y-%m-%d %H:%M:%S.%f", True),
        ("%Y-%m-%dT%H:%M:%S.%f", True),
        ("%Y-%m-%d %H:%M:%S", True),
        ("%Y-%m-%dT%H:%M:%S", True),
        ("%Y-%m-%d %H:%M", True),
        ("%Y-%m-%dT%H:%M", True),
        ("%Y-%m-%d", False),
        ("%d/%m/%Y %H:%M:%S", True),
        ("%d/%m/%Y %H:%M", True),
        ("%d/%m/%Y", False),
        ("%Y/%m/%d %H:%M:%S", True),
        ("%Y/%m/%d %H:%M", True),
        ("%Y/%m/%d", False),
    )

    def __init__(
        self,
        status_permitidos: Iterable[str | StatusVenda] | None = None,
        rejeitar_ids_duplicados: bool = False,
    ) -> None:
        self._rejeitar_ids_duplicados = rejeitar_ids_duplicados
        self._status_customizados: dict[str, StatusVenda | str] | None = None
        if status_permitidos is not None:
            mapa: dict[str, StatusVenda | str] = {}
            for item in status_permitidos:
                if isinstance(item, StatusVenda):
                    mapa[_normalizar_texto_chave(item.value)] = item
                else:
                    limpo = item.strip()
                    if not limpo:
                        continue
                    try:
                        enum_st = StatusVenda.normalizar(limpo)
                        mapa[_normalizar_texto_chave(enum_st.value)] = enum_st
                    except ValueError:
                        mapa[_normalizar_texto_chave(limpo)] = limpo.lower()
            self._status_customizados = mapa

    @classmethod
    def parse_data_hora_com_info(cls, texto: str) -> tuple[datetime, bool]:
        """Analisa uma string de data/hora retornando (datetime, possui_hora)."""
        limpo = texto.strip()
        if not limpo:
            raise ValueError("Data/hora vazia.")

        for formato, possui_hora in cls._FORMATOS_DATA_HORA:
            try:
                return datetime.strptime(limpo, formato), possui_hora
            except ValueError:
                continue

        if "-" in limpo:
            iso_candidato = limpo[:-1] + "+00:00" if limpo.endswith(("Z", "z")) else limpo
            try:
                dt = datetime.fromisoformat(iso_candidato)
                possui_hora = ("T" in limpo.upper()) or (" " in limpo) or (":" in limpo)
                return dt, possui_hora
            except ValueError:
                pass

        raise ValueError(f"Data/hora em formato inválido: '{limpo}'")

    @classmethod
    def parse_data_hora(cls, texto: str) -> datetime:
        """Analisa uma string de data/hora para datetime."""
        dt, _ = cls.parse_data_hora_com_info(texto)
        return dt

    def _validar_status(self, texto: str) -> StatusVenda | str:
        if self._status_customizados is None:
            return StatusVenda.normalizar(texto)

        chave_bruta = _normalizar_texto_chave(texto).replace(" ", "_")
        try:
            enum_st = StatusVenda.normalizar(texto)
            chave_enum = _normalizar_texto_chave(enum_st.value)
            if chave_enum in self._status_customizados:
                return self._status_customizados[chave_enum]
        except ValueError:
            pass

        if chave_bruta in self._status_customizados:
            return self._status_customizados[chave_bruta]
        raise ValueError(f"Status desconhecido: '{texto.strip()}'")

    @staticmethod
    def _parse_inteiro_positivo(texto: str, nome_campo: str) -> int:
        if "_" in texto:
            raise ValueError(f"{nome_campo} inválido (esperado inteiro positivo): '{texto}'")
        try:
            valor = int(texto)
        except ValueError as exc:
            raise ValueError(
                f"{nome_campo} inválido (esperado inteiro positivo): '{texto}'"
            ) from exc
        if valor <= 0:
            raise ValueError(f"{nome_campo} deve ser maior que zero: {valor}")
        return valor

    @staticmethod
    def _parse_decimal_positivo(texto: str, nome_campo: str) -> Decimal:
        if "_" in texto:
            raise ValueError(f"{nome_campo} inválido (esperado número positivo): '{texto}'")
        try:
            valor = Decimal(texto)
        except InvalidOperation as exc:
            raise ValueError(
                f"{nome_campo} inválido (esperado número positivo): '{texto}'"
            ) from exc
        if not valor.is_finite():
            raise ValueError(f"{nome_campo} deve ser um número finito: '{texto}'")
        if valor <= 0:
            raise ValueError(f"{nome_campo} deve ser maior que zero: {texto}")
        return valor

    def validar_linha(
        self,
        valores: Sequence[str],
        indices_colunas: dict[str, int],
        total_colunas_esperado: int,
        ids_vistos: set[str] | None = None,
    ) -> RegistroVenda:
        """Valida uma linha de dados e retorna RegistroVenda ou lança ValueError."""
        qtd_colunas = len(valores)
        if qtd_colunas < total_colunas_esperado:
            raise ValueError(
                f"Colunas faltantes: esperado {total_colunas_esperado}, encontrado {qtd_colunas}"
            )
        if qtd_colunas > total_colunas_esperado:
            raise ValueError(
                f"Colunas extras: esperado {total_colunas_esperado}, encontrado {qtd_colunas}"
            )

        erros: list[str] = []

        def extrair_obrigatorio(campo: str) -> str:
            bruto = valores[indices_colunas[campo]].strip()
            if not bruto:
                erros.append(f"Campo obrigatório vazio: '{campo}'")
            return bruto

        id_transacao = extrair_obrigatorio("id_transacao")
        if (
            id_transacao
            and self._rejeitar_ids_duplicados
            and ids_vistos is not None
            and id_transacao in ids_vistos
        ):
            erros.append(f"Identificador de transação duplicado: '{id_transacao}'")

        data_raw = extrair_obrigatorio("data_hora")
        data_hora: datetime | None = None
        if data_raw:
            try:
                data_hora = self.parse_data_hora(data_raw)
            except ValueError as exc:
                erros.append(str(exc))

        produto = extrair_obrigatorio("produto")
        categoria = extrair_obrigatorio("categoria")

        qtd_raw = extrair_obrigatorio("quantidade")
        quantidade: int | None = None
        if qtd_raw:
            try:
                quantidade = self._parse_inteiro_positivo(qtd_raw, "Quantidade")
            except ValueError as exc:
                erros.append(str(exc))

        preco_raw = extrair_obrigatorio("preco_unitario")
        preco_unitario: Decimal | None = None
        if preco_raw:
            try:
                preco_unitario = self._parse_decimal_positivo(preco_raw, "Preço unitário")
            except ValueError as exc:
                erros.append(str(exc))

        regiao = extrair_obrigatorio("regiao")

        status_raw = extrair_obrigatorio("status")
        status: StatusVenda | str | None = None
        if status_raw:
            try:
                status = self._validar_status(status_raw)
            except ValueError as exc:
                erros.append(str(exc))

        if erros:
            raise ValueError("; ".join(erros))

        assert data_hora is not None
        assert quantidade is not None
        assert preco_unitario is not None
        assert status is not None

        if self._rejeitar_ids_duplicados and ids_vistos is not None:
            ids_vistos.add(id_transacao)

        return RegistroVenda(
            id_transacao=id_transacao,
            data_hora=data_hora,
            produto=produto,
            categoria=categoria,
            quantidade=quantidade,
            preco_unitario=preco_unitario,
            regiao=regiao,
            status=status,
        )


class _RastreadorLinhasBrutas:
    """Iterador intermediário que preserva número da linha e texto bruto para o módulo csv."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._buffer_linhas: list[str] = []
        self.linha_atual: int = 0
        self.inicio_registro: int = 1

    def __iter__(self) -> Iterator[str]:
        return self

    def __next__(self) -> str:
        linha = self._stream.__next__()
        self.linha_atual += 1
        if not self._buffer_linhas:
            self.inicio_registro = self.linha_atual
        self._buffer_linhas.append(linha.rstrip("\r\n"))
        return linha

    def consumir_bruto(self) -> tuple[int, str]:
        """Retorna (numero_linha_inicial, conteudo_bruto) e limpa o buffer."""
        num_linha = self.inicio_registro
        bruto = "\n".join(self._buffer_linhas)
        self._buffer_linhas.clear()
        return num_linha, bruto


class LeitorVendasCSV:
    """Responsável pela leitura de arquivos/textos CSV com descarte resiliente de falhas."""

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

    _ALIASES_COLUNAS: dict[str, str] = {
        "id_transacao": "id_transacao",
        "id": "id_transacao",
        "identificador": "id_transacao",
        "identificador_transacao": "id_transacao",
        "identificador_da_transacao": "id_transacao",
        "transaction_id": "id_transacao",
        "tx_id": "id_transacao",
        "codigo_transacao": "id_transacao",
        "data_hora": "data_hora",
        "data": "data_hora",
        "data_venda": "data_hora",
        "timestamp": "data_hora",
        "datetime": "data_hora",
        "date": "data_hora",
        "created_at": "data_hora",
        "produto": "produto",
        "nome_produto": "produto",
        "item": "produto",
        "product": "produto",
        "product_name": "produto",
        "categoria": "categoria",
        "category": "categoria",
        "quantidade": "quantidade",
        "qtd": "quantidade",
        "qtde": "quantidade",
        "qty": "quantidade",
        "quantity": "quantidade",
        "preco_unitario": "preco_unitario",
        "preco": "preco_unitario",
        "valor_unitario": "preco_unitario",
        "unit_price": "preco_unitario",
        "price": "preco_unitario",
        "regiao": "regiao",
        "region": "regiao",
        "status": "status",
        "status_venda": "status",
        "status_da_venda": "status",
        "situacao": "status",
        "sale_status": "status",
    }

    def __init__(
        self,
        delimitador: str = ",",
        aspas: str = '"',
        mapeamento_colunas: dict[str, str] | None = None,
        validador: ValidadorRegistroVenda | None = None,
        ignorar_linhas_vazias: bool = False,
    ) -> None:
        self._delimitador = delimitador
        self._aspas = aspas
        self._mapeamento_customizado = (
            {
                campo: _normalizar_nome_coluna(nome_csv)
                for campo, nome_csv in mapeamento_colunas.items()
            }
            if mapeamento_colunas
            else None
        )
        self._validador = validador or ValidadorRegistroVenda()
        self._ignorar_linhas_vazias = ignorar_linhas_vazias

    def _mapear_cabecalho(self, cabecalho: Sequence[str]) -> dict[str, int]:
        """Mapeia os campos canônicos obrigatórios para seus índices no CSV."""
        if not cabecalho:
            raise ErroEsquemaCSV("Cabeçalho CSV vazio.")

        reverso_customizado: dict[str, str] = {}
        if self._mapeamento_customizado:
            for campo_canonico, nome_csv_norm in self._mapeamento_customizado.items():
                if campo_canonico not in self.CAMPOS_OBRIGATORIOS:
                    raise ErroEsquemaCSV(
                        f"Campo desconhecido no mapeamento: '{campo_canonico}'"
                    )
                reverso_customizado[nome_csv_norm] = campo_canonico

        indices: dict[str, int] = {}
        for idx, nome_bruto in enumerate(cabecalho):
            nome_norm = _normalizar_nome_coluna(nome_bruto)
            campo_canonico = (
                reverso_customizado.get(nome_norm)
                if self._mapeamento_customizado is not None
                else self._ALIASES_COLUNAS.get(nome_norm)
            )
            if campo_canonico is None and self._mapeamento_customizado is not None:
                campo_canonico = self._ALIASES_COLUNAS.get(nome_norm)

            if campo_canonico is not None:
                if campo_canonico in indices:
                    raise ErroEsquemaCSV(
                        f"Coluna duplicada no cabeçalho para '{campo_canonico}': '{nome_bruto}'"
                    )
                indices[campo_canonico] = idx

        faltantes = [c for c in self.CAMPOS_OBRIGATORIOS if c not in indices]
        if faltantes:
            raise ErroEsquemaCSV(
                "Colunas obrigatórias ausentes no cabeçalho: " + ", ".join(faltantes)
            )
        return indices

    def carregar_arquivo(
        self, caminho: str | Path, encoding: str = "utf-8-sig"
    ) -> ResultadoCarregamento:
        """Lê e valida um arquivo CSV a partir do sistema de arquivos."""
        path = Path(caminho)
        with path.open("r", encoding=encoding, newline="") as arquivo:
            return self.carregar_stream(arquivo)

    def carregar_texto(self, conteudo_csv: str) -> ResultadoCarregamento:
        """Lê e valida conteúdo textual CSV mantido em memória."""
        if not isinstance(conteudo_csv, str):
            raise TypeError("conteudo_csv deve ser uma string.")
        texto = conteudo_csv[1:] if conteudo_csv.startswith("\ufeff") else conteudo_csv
        with io.StringIO(texto, newline="") as buffer:
            return self.carregar_stream(buffer)

    def carregar_stream(self, stream: TextIO) -> ResultadoCarregamento:
        """Lê e valida um fluxo textual CSV sem interromper a leitura em linhas inválidas."""
        rastreador = _RastreadorLinhasBrutas(stream)
        reader = csv.reader(
            rastreador,
            delimiter=self._delimitador,
            quotechar=self._aspas,
        )

        cabecalho: list[str] | None = None
        while True:
            try:
                linha_cabecalho = next(reader)
            except StopIteration:
                return ResultadoCarregamento(
                    registros=(),
                    qualidade=SumarioQualidadeDados(0, 0, 0, ()),
                )
            except csv.Error as exc:
                num_linha, bruto = rastreador.consumir_bruto()
                raise ErroEsquemaCSV(
                    f"Erro de sintaxe CSV no cabeçalho (linha {num_linha}): {exc} | Dados: {bruto!r}"
                ) from exc

            rastreador.consumir_bruto()
            if linha_cabecalho:
                cabecalho = linha_cabecalho
                break

        assert cabecalho is not None
        indices_colunas = self._mapear_cabecalho(cabecalho)
        total_colunas = len(cabecalho)

        registros_validos: list[RegistroVenda] = []
        erros: list[ErroLeituraCSV] = []
        ids_vistos: set[str] = set()
        total_processadas = 0
        ultima_linha_erro_csv = -1

        while True:
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error as exc:
                num_linha, bruto = rastreador.consumir_bruto()
                total_processadas += 1
                erros.append(
                    ErroLeituraCSV(
                        numero_linha=num_linha,
                        dados_brutos=bruto,
                        motivo=f"Erro de sintaxe CSV: {exc}",
                    )
                )
                if rastreador.linha_atual == ultima_linha_erro_csv:
                    break
                ultima_linha_erro_csv = rastreador.linha_atual
                reader = csv.reader(
                    rastreador,
                    delimiter=self._delimitador,
                    quotechar=self._aspas,
                )
                continue

            num_linha, bruto = rastreador.consumir_bruto()
            if not row and self._ignorar_linhas_vazias:
                continue

            total_processadas += 1
            try:
                registro = self._validador.validar_linha(
                    valores=row,
                    indices_colunas=indices_colunas,
                    total_colunas_esperado=total_colunas,
                    ids_vistos=ids_vistos,
                )
                registros_validos.append(registro)
            except ValueError as exc:
                erros.append(
                    ErroLeituraCSV(
                        numero_linha=num_linha,
                        dados_brutos=bruto,
                        motivo=str(exc),
                    )
                )

        qualidade = SumarioQualidadeDados(
            total_linhas_processadas=total_processadas,
            total_linhas_validas=len(registros_validos),
            total_linhas_invalidas=len(erros),
            erros=tuple(erros),
        )
        return ResultadoCarregamento(
            registros=tuple(registros_validos),
            qualidade=qualidade,
        )


# ---------------------------------------------------------------------------
# Filtragem e agregação de métricas
# ---------------------------------------------------------------------------


class FiltradorVendas:
    """Aplica filtros opcionais de período, categoria, região e status."""

    @staticmethod
    def resolver_data_limite(
        valor: datetime | date | str | None, fim_do_dia: bool
    ) -> datetime | None:
        """Converte entrada de filtro de data em datetime (ajustando fim do dia)."""
        if valor is None:
            return None
        if isinstance(valor, datetime):
            return valor
        if isinstance(valor, date):
            return datetime.combine(valor, time.max if fim_do_dia else time.min)
        if isinstance(valor, str):
            dt, possui_hora = ValidadorRegistroVenda.parse_data_hora_com_info(valor)
            if not possui_hora and fim_do_dia:
                return datetime.combine(dt.date(), time.max)
            return dt
        raise TypeError(f"Tipo inválido para data de filtro: {type(valor).__name__}")

    @staticmethod
    def _normalizar_status_chave(valor: StatusVenda | str) -> str:
        if isinstance(valor, StatusVenda):
            return _normalizar_texto_chave(valor.value)
        try:
            return _normalizar_texto_chave(StatusVenda.normalizar(valor).value)
        except ValueError:
            return _normalizar_texto_chave(valor).replace(" ", "_")

    @classmethod
    def _normalizar_colecao_filtro(
        cls,
        valor: StatusVenda | str | Iterable[StatusVenda | str] | None,
        normalizador: Callable[[Any], str],
    ) -> tuple[set[str] | None, list[str] | None]:
        if valor is None:
            return None, None
        if isinstance(valor, (str, StatusVenda)):
            itens = [valor]
        else:
            itens = list(valor)

        chaves = {normalizador(item) for item in itens}
        rotulos = [
            item.value if isinstance(item, Enum) else str(item).strip()
            for item in itens
        ]
        return chaves, rotulos

    def filtrar(
        self, registros: Sequence[RegistroVenda], filtro: FiltroVendas
    ) -> tuple[list[RegistroVenda], dict[str, Any], datetime | None, datetime | None]:
        """Filtra os registros e retorna (filtrados, resumo_filtros, dt_inicio, dt_fim)."""
        dt_inicio = self.resolver_data_limite(filtro.data_inicio, fim_do_dia=False)
        dt_fim = self.resolver_data_limite(filtro.data_fim, fim_do_dia=True)

        if dt_inicio is not None and dt_fim is not None:
            if _comparar_datetimes(dt_inicio, dt_fim) > 0:
                raise ValueError("data_inicio não pode ser posterior a data_fim.")

        cats_norm, cats_rotulos = self._normalizar_colecao_filtro(
            filtro.categoria, _normalizar_texto_chave
        )
        regs_norm, regs_rotulos = self._normalizar_colecao_filtro(
            filtro.regiao, _normalizar_texto_chave
        )
        status_norm, status_rotulos = self._normalizar_colecao_filtro(
            filtro.status, self._normalizar_status_chave
        )

        filtrados: list[RegistroVenda] = []
        for reg in registros:
            if dt_inicio is not None and _comparar_datetimes(reg.data_hora, dt_inicio) < 0:
                continue
            if dt_fim is not None and _comparar_datetimes(reg.data_hora, dt_fim) > 0:
                continue
            if cats_norm is not None and _normalizar_texto_chave(reg.categoria) not in cats_norm:
                continue
            if regs_norm is not None and _normalizar_texto_chave(reg.regiao) not in regs_norm:
                continue
            if (
                status_norm is not None
                and self._normalizar_status_chave(reg.status) not in status_norm
            ):
                continue
            filtrados.append(reg)

        filtros_aplicados: dict[str, Any] = {}
        if cats_rotulos is not None:
            filtros_aplicados["categoria"] = cats_rotulos
        if regs_rotulos is not None:
            filtros_aplicados["regiao"] = regs_rotulos
        if status_rotulos is not None:
            filtros_aplicados["status"] = status_rotulos

        return filtrados, filtros_aplicados, dt_inicio, dt_fim


class AgregadorMetricasVendas:
    """Calcula métricas gerais, agregações dimensionais e rankings de produtos."""

    def calcular_metricas_gerais(
        self, registros: Sequence[RegistroVenda]
    ) -> MetricasGerais:
        """Calcula receita total, itens, número de transações e ticket médio."""
        numero_transacoes = len(registros)
        quantidade_total = sum(reg.quantidade for reg in registros)
        receita_total = sum((reg.valor_total for reg in registros), Decimal("0.00"))
        ticket_medio = (
            receita_total / numero_transacoes
            if numero_transacoes > 0
            else Decimal("0.00")
        )
        return MetricasGerais(
            receita_total=receita_total,
            quantidade_total_itens=quantidade_total,
            numero_transacoes_validas=numero_transacoes,
            ticket_medio=ticket_medio,
        )

    def agregar_por_dimensao(
        self,
        registros: Sequence[RegistroVenda],
        extrator: Callable[[RegistroVenda], str],
    ) -> list[AgregacaoDimensao]:
        """Agrega receita, quantidade e participação por um atributo textual."""
        receita_geral = sum((reg.valor_total for reg in registros), Decimal("0.00"))
        grupos: dict[str, dict[str, Any]] = {}

        for reg in registros:
            rotulo = " ".join(extrator(reg).strip().split())
            chave = _normalizar_texto_chave(rotulo)
            if chave not in grupos:
                grupos[chave] = {
                    "nome": rotulo,
                    "receita": Decimal("0.00"),
                    "quantidade": 0,
                    "transacoes": 0,
                }
            acum = grupos[chave]
            acum["receita"] += reg.valor_total
            acum["quantidade"] += reg.quantidade
            acum["transacoes"] += 1

        resultado: list[AgregacaoDimensao] = []
        for acum in grupos.values():
            receita = acum["receita"]
            transacoes = acum["transacoes"]
            ticket = receita / transacoes if transacoes > 0 else Decimal("0.00")
            participacao = (
                (receita / receita_geral) * Decimal("100")
                if receita_geral > 0
                else Decimal("0.00")
            )
            resultado.append(
                AgregacaoDimensao(
                    nome=acum["nome"],
                    receita_total=receita,
                    quantidade_total=acum["quantidade"],
                    numero_transacoes=transacoes,
                    ticket_medio=ticket,
                    participacao_receita_percentual=participacao,
                )
            )

        resultado.sort(
            key=lambda item: (-item.receita_total, -item.quantidade_total, item.nome.casefold())
        )
        return resultado

    def gerar_ranking_produtos(
        self,
        registros: Sequence[RegistroVenda],
        top_n: int = 5,
        criterio: CriterioRanking | str = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Gera o ranking top-N dos produtos por receita ou quantidade."""
        if top_n < 0:
            raise ValueError("top_n deve ser maior ou igual a zero.")

        criterio_norm = CriterioRanking.normalizar(criterio)
        if criterio_norm == CriterioRanking.AMBOS:
            raise ValueError(
                "Para ranking único, informe 'receita' ou 'quantidade'."
            )

        if top_n == 0 or not registros:
            return []

        acumulado: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "produto": "",
                "receita": Decimal("0.00"),
                "quantidade": 0,
                "transacoes": 0,
            }
        )

        for reg in registros:
            nome_limpo = " ".join(reg.produto.strip().split())
            chave = nome_limpo.casefold()
            entrada = acumulado[chave]
            if not entrada["produto"]:
                entrada["produto"] = nome_limpo
            entrada["receita"] += reg.valor_total
            entrada["quantidade"] += reg.quantidade
            entrada["transacoes"] += 1

        if criterio_norm == CriterioRanking.RECEITA:
            ordenados = sorted(
                acumulado.values(),
                key=lambda d: (-d["receita"], -d["quantidade"], d["produto"].casefold()),
            )
        else:
            ordenados = sorted(
                acumulado.values(),
                key=lambda d: (-d["quantidade"], -d["receita"], d["produto"].casefold()),
            )

        ranking: list[ItemRankingProduto] = []
        for idx, item in enumerate(ordenados[:top_n], start=1):
            qtd = item["quantidade"]
            receita = item["receita"]
            preco_medio = receita / qtd if qtd > 0 else Decimal("0.00")
            ranking.append(
                ItemRankingProduto(
                    posicao=idx,
                    produto=item["produto"],
                    receita_total=receita,
                    quantidade_total=qtd,
                    numero_transacoes=item["transacoes"],
                    preco_medio_unitario=preco_medio,
                )
            )
        return ranking


# ---------------------------------------------------------------------------
# Fachada principal do sistema
# ---------------------------------------------------------------------------


class AnalisadorVendasCSV:
    """Fachada principal para carga, filtragem, agregação e geração de relatórios."""

    def __init__(
        self,
        delimitador: str = ",",
        aspas: str = '"',
        mapeamento_colunas: dict[str, str] | None = None,
        status_permitidos: Iterable[str | StatusVenda] | None = None,
        rejeitar_ids_duplicados: bool = False,
        ignorar_linhas_vazias: bool = False,
    ) -> None:
        validador = ValidadorRegistroVenda(
            status_permitidos=status_permitidos,
            rejeitar_ids_duplicados=rejeitar_ids_duplicados,
        )
        self._leitor = LeitorVendasCSV(
            delimitador=delimitador,
            aspas=aspas,
            mapeamento_colunas=mapeamento_colunas,
            validador=validador,
            ignorar_linhas_vazias=ignorar_linhas_vazias,
        )
        self._filtrador = FiltradorVendas()
        self._agregador = AgregadorMetricasVendas()
        self._registros: list[RegistroVenda] = []
        self._erros: list[ErroLeituraCSV] = []
        self._total_linhas_processadas: int = 0

    @classmethod
    def de_arquivo(
        cls,
        caminho: str | Path,
        encoding: str = "utf-8-sig",
        **kwargs: Any,
    ) -> AnalisadorVendasCSV:
        """Cria um analisador e carrega imediatamente os dados de um arquivo CSV."""
        instancia = cls(**kwargs)
        instancia.carregar_arquivo(caminho, encoding=encoding)
        return instancia

    @classmethod
    def de_texto(cls, conteudo_csv: str, **kwargs: Any) -> AnalisadorVendasCSV:
        """Cria um analisador e carrega imediatamente os dados de um CSV em memória."""
        instancia = cls(**kwargs)
        instancia.carregar_texto(conteudo_csv)
        return instancia

    @property
    def registros(self) -> tuple[RegistroVenda, ...]:
        """Registros válidos atualmente carregados."""
        return tuple(self._registros)

    @property
    def erros(self) -> tuple[ErroLeituraCSV, ...]:
        """Erros registrados nas linhas descartadas."""
        return tuple(self._erros)

    @property
    def qualidade_dados(self) -> SumarioQualidadeDados:
        """Sumário atual da qualidade dos dados carregados."""
        return SumarioQualidadeDados(
            total_linhas_processadas=self._total_linhas_processadas,
            total_linhas_validas=len(self._registros),
            total_linhas_invalidas=len(self._erros),
            erros=tuple(self._erros),
        )

    def _aplicar_resultado_carregamento(
        self, resultado: ResultadoCarregamento, acumular: bool
    ) -> ResultadoCarregamento:
        if acumular:
            self._registros.extend(resultado.registros)
            self._erros.extend(resultado.erros)
            self._total_linhas_processadas += resultado.total_linhas_processadas
        else:
            self._registros = list(resultado.registros)
            self._erros = list(resultado.erros)
            self._total_linhas_processadas = resultado.total_linhas_processadas
        return resultado

    def carregar_arquivo(
        self,
        caminho: str | Path,
        encoding: str = "utf-8-sig",
        acumular: bool = False,
    ) -> ResultadoCarregamento:
        """Carrega registros de um arquivo CSV no disco."""
        resultado = self._leitor.carregar_arquivo(caminho, encoding=encoding)
        return self._aplicar_resultado_carregamento(resultado, acumular=acumular)

    def carregar_texto(
        self, conteudo_csv: str, acumular: bool = False
    ) -> ResultadoCarregamento:
        """Carrega registros a partir de uma string CSV em memória."""
        resultado = self._leitor.carregar_texto(conteudo_csv)
        return self._aplicar_resultado_carregamento(resultado, acumular=acumular)

    def filtrar(
        self,
        data_inicio: datetime | date | str | None = None,
        data_fim: datetime | date | str | None = None,
        categoria: str | Iterable[str] | None = None,
        regiao: str | Iterable[str] | None = None,
        status: StatusVenda | str | Iterable[StatusVenda | str] | None = None,
        filtro: FiltroVendas | None = None,
    ) -> list[RegistroVenda]:
        """Filtra os registros válidos por período, categoria, região e status."""
        criterio = filtro or FiltroVendas(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        filtrados, _, _, _ = self._filtrador.filtrar(self._registros, criterio)
        return filtrados

    def calcular_metricas(
        self, registros: Sequence[RegistroVenda] | None = None
    ) -> MetricasGerais:
        """Calcula métricas gerais sobre os registros fornecidos ou todos os válidos."""
        alvo = self._registros if registros is None else registros
        return self._agregador.calcular_metricas_gerais(alvo)

    def agregar_por_categoria(
        self, registros: Sequence[RegistroVenda] | None = None
    ) -> list[AgregacaoDimensao]:
        """Agrega receita e quantidade por categoria."""
        alvo = self._registros if registros is None else registros
        return self._agregador.agregar_por_dimensao(alvo, lambda r: r.categoria)

    def agregar_por_regiao(
        self, registros: Sequence[RegistroVenda] | None = None
    ) -> list[AgregacaoDimensao]:
        """Agrega receita e quantidade por região."""
        alvo = self._registros if registros is None else registros
        return self._agregador.agregar_por_dimensao(alvo, lambda r: r.regiao)

    def ranking_produtos(
        self,
        registros: Sequence[RegistroVenda] | None = None,
        top_n: int = 5,
        criterio: CriterioRanking | str = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Gera o ranking top-N de produtos por receita ou quantidade."""
        alvo = self._registros if registros is None else registros
        return self._agregador.gerar_ranking_produtos(
            alvo, top_n=top_n, criterio=criterio
        )

    def gerar_relatorio(
        self,
        data_inicio: datetime | date | str | None = None,
        data_fim: datetime | date | str | None = None,
        categoria: str | Iterable[str] | None = None,
        regiao: str | Iterable[str] | None = None,
        status: StatusVenda | str | Iterable[StatusVenda | str] | None = None,
        top_n: int = 5,
        criterio_ranking: CriterioRanking | str = CriterioRanking.AMBOS,
        filtro: FiltroVendas | None = None,
    ) -> RelatorioVendas:
        """Gera o relatório estruturado completo aplicando os filtros solicitados."""
        if top_n < 0:
            raise ValueError("top_n deve ser maior ou igual a zero.")

        criterio_rank = CriterioRanking.normalizar(criterio_ranking)
        criterio_filtro = filtro or FiltroVendas(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )

        filtrados, filtros_aplicados, dt_inicio, dt_fim = self._filtrador.filtrar(
            self._registros, criterio_filtro
        )

        if filtrados:
            dt_min = min(filtrados, key=lambda r: _chave_ordenacao_datetime(r.data_hora)).data_hora
            dt_max = max(filtrados, key=lambda r: _chave_ordenacao_datetime(r.data_hora)).data_hora
            obs_inicio = dt_min.isoformat()
            obs_fim = dt_max.isoformat()
        else:
            obs_inicio = None
            obs_fim = None

        periodo = PeriodoAnalisado(
            filtro_data_inicio=dt_inicio.isoformat() if dt_inicio else None,
            filtro_data_fim=dt_fim.isoformat() if dt_fim else None,
            data_inicial_observada=obs_inicio,
            data_final_observada=obs_fim,
            filtros_aplicados=filtros_aplicados,
        )

        metricas = self._agregador.calcular_metricas_gerais(filtrados)
        por_categoria = tuple(self.agregar_por_categoria(filtrados))
        por_regiao = tuple(self.agregar_por_regiao(filtrados))

        rank_receita: tuple[ItemRankingProduto, ...] = ()
        rank_quantidade: tuple[ItemRankingProduto, ...] = ()
        if criterio_rank in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            rank_receita = tuple(
                self._agregador.gerar_ranking_produtos(
                    filtrados, top_n=top_n, criterio=CriterioRanking.RECEITA
                )
            )
        if criterio_rank in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            rank_quantidade = tuple(
                self._agregador.gerar_ranking_produtos(
                    filtrados, top_n=top_n, criterio=CriterioRanking.QUANTIDADE
                )
            )

        return RelatorioVendas(
            periodo=periodo,
            metricas_gerais=metricas,
            por_categoria=por_categoria,
            por_regiao=por_regiao,
            ranking_produtos_por_receita=rank_receita,
            ranking_produtos_por_quantidade=rank_quantidade,
            criterio_ranking=criterio_rank,
            top_n=top_n,
            qualidade_dados=self.qualidade_dados,
        )


# ---------------------------------------------------------------------------
# Demonstração de uso quando executado diretamente
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    CSV_EXEMPLO = """id_transacao,data_hora,produto,categoria,quantidade,preco_unitario,regiao,status
TX001,2026-01-05 10:15:00,Notebook Pro,Eletrônicos,2,4500.00,Sudeste,concluida
TX002,2026-01-06 14:20:00,Mouse Sem Fio,Eletrônicos,5,120.00,Sul,concluida
TX003,07/01/2026 09:00,Cadeira Ergonômica,Móveis,3,950.00,Sudeste,aprovada
TX004,2026-01-08 16:45:00,Mouse Sem Fio,Eletrônicos,10,115.00,Nordeste,concluida
TX005,2026-01-10 11:30:00,Teclado Mecânico,Eletrônicos,4,350.00,Sul,cancelada
TX006,2026-02-01 08:10:00,Mesa de Escritório,Móveis,1,1200.00,Centro-Oeste,concluida
TX007,data-invalida,Monitor 27,Eletrônicos,1,1800.00,Sudeste,concluida
TX008,2026-01-12 10:00:00,,Eletrônicos,0,-50.00,Sul,status_inexistente
TX009,2026-01-13 12:00:00,Webcam HD,Eletrônicos,2,250.00,Norte
TX010,2026-01-14 15:00:00,Headset USB,Eletrônicos,abc,199.90,Sul,concluida,coluna_extra
"""

    analisador = AnalisadorVendasCSV.de_texto(CSV_EXEMPLO)

    relatorio = analisador.gerar_relatorio(
        data_inicio="2026-01-01",
        data_fim="2026-01-31",
        status=["concluida", "aprovada"],
        top_n=3,
        criterio_ranking=CriterioRanking.AMBOS,
    )

    print(relatorio.para_texto())
    print("\n--- SAÍDA JSON ---\n")
    print(relatorio.para_json())
