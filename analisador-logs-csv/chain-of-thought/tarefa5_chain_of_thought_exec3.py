from __future__ import annotations

import csv
import io
import json
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Sequence,
    Set,
    TextIO,
    Tuple,
    Union,
)


# ============================================================================
# Exceções do Domínio
# ============================================================================


class AnalisadorVendasError(Exception):
    """Exceção base para falhas do sistema de análise de vendas."""


class ErroLeituraArquivoError(AnalisadorVendasError):
    """Erro ao abrir ou decodificar um arquivo CSV em disco."""


class FormatoCSVInvalidoError(AnalisadorVendasError):
    """Erro estrutural no cabeçalho ou no formato geral da fonte CSV."""


class DadosNaoCarregadosError(AnalisadorVendasError):
    """Erro lançado ao tentar consultar dados antes de carregar uma fonte CSV."""


class FiltroInvalidoError(AnalisadorVendasError):
    """Erro de validação nos parâmetros de filtragem ou ranqueamento."""


class RegistroVendaInvalidoError(AnalisadorVendasError):
    """Erro interno de validação para uma linha individual do CSV."""


# ============================================================================
# Funções Auxiliares de Normalização e Conversão
# ============================================================================


_FORMATOS_DATA_APENAS: Tuple[str, ...] = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%Y/%m/%d",
)

_FORMATOS_DATA_HORA: Tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
)

_CEM = Decimal("100")
_DUAS_CASAS = Decimal("0.01")


def _remover_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(ch for ch in normalizado if not unicodedata.combining(ch))


def _normalizar_chave_cabecalho(nome: str) -> str:
    limpo = nome.lstrip("\ufeff").strip().lower()
    limpo = _remover_acentos(limpo)
    return limpo.replace("/", "_").replace(" ", "_").replace("-", "_")


def _arredondar_decimal(valor: Decimal) -> Decimal:
    return valor.quantize(_DUAS_CASAS, rounding=ROUND_HALF_UP)


def _decimal_para_float(valor: Decimal) -> float:
    return float(_arredondar_decimal(valor))


def _normalizar_datetime_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parsear_data_hora(
    valor: str,
    fim_do_dia_se_apenas_data: bool = False,
) -> datetime:
    limpo = valor.strip()
    if not limpo:
        raise ValueError("Data/hora vazia.")

    for fmt in _FORMATOS_DATA_APENAS:
        try:
            dt = datetime.strptime(limpo, fmt)
            if fim_do_dia_se_apenas_data:
                return datetime.combine(dt.date(), time.max)
            return dt
        except ValueError:
            continue

    for fmt in _FORMATOS_DATA_HORA:
        try:
            return datetime.strptime(limpo, fmt)
        except ValueError:
            continue

    iso_candidato = f"{limpo[:-1]}+00:00" if limpo.endswith(("Z", "z")) else limpo
    try:
        dt_iso = datetime.fromisoformat(iso_candidato)
    except ValueError as exc:
        raise ValueError(f"Data/hora em formato inválido: '{limpo}'.") from exc

    dt_iso = _normalizar_datetime_naive(dt_iso)
    apenas_data = (
        "T" not in limpo
        and "t" not in limpo
        and " " not in limpo
        and ":" not in limpo
    )
    if apenas_data and fim_do_dia_se_apenas_data:
        return datetime.combine(dt_iso.date(), time.max)
    return dt_iso


def _parsear_inteiro_positivo(valor: str, nome_campo: str) -> int:
    limpo = valor.strip()
    if not limpo:
        raise ValueError(f"Campo '{nome_campo}' vazio.")
    if "_" in limpo:
        raise ValueError(f"Campo '{nome_campo}' não é um inteiro válido: '{limpo}'.")
    try:
        numero = int(limpo)
    except ValueError as exc:
        raise ValueError(
            f"Campo '{nome_campo}' não é um inteiro válido: '{limpo}'."
        ) from exc
    if numero <= 0:
        raise ValueError(
            f"Campo '{nome_campo}' deve ser maior que zero: '{limpo}'."
        )
    return numero


def _parsear_decimal_positivo(valor: str, nome_campo: str) -> Decimal:
    limpo = valor.strip()
    if not limpo:
        raise ValueError(f"Campo '{nome_campo}' vazio.")
    if "_" in limpo:
        raise ValueError(
            f"Campo '{nome_campo}' não é um valor numérico válido: '{limpo}'."
        )
    if "," in limpo and "." not in limpo and limpo.count(",") == 1:
        limpo = limpo.replace(",", ".")
    try:
        numero = Decimal(limpo)
    except InvalidOperation as exc:
        raise ValueError(
            f"Campo '{nome_campo}' não é um valor numérico válido: '{valor.strip()}'."
        ) from exc
    if not numero.is_finite():
        raise ValueError(
            f"Campo '{nome_campo}' deve ser um número finito: '{valor.strip()}'."
        )
    if numero <= Decimal("0"):
        raise ValueError(
            f"Campo '{nome_campo}' deve ser maior que zero: '{valor.strip()}'."
        )
    return numero


def _validar_texto_obrigatorio(valor: str, nome_campo: str) -> str:
    limpo = valor.strip()
    if not limpo:
        raise ValueError(f"Campo obrigatório '{nome_campo}' vazio.")
    return limpo


# ============================================================================
# Enumerações e Entidades de Domínio
# ============================================================================


class StatusVenda(str, Enum):
    """Status válidos de uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    REEMBOLSADA = "reembolsada"

    @classmethod
    def from_str(cls, valor: str) -> StatusVenda:
        if not isinstance(valor, str) or not valor.strip():
            raise ValueError("Status da venda vazio.")
        chave = _remover_acentos(valor.strip().lower()).replace(" ", "_")
        aliases: Dict[str, StatusVenda] = {
            "concluida": cls.CONCLUIDA,
            "concluido": cls.CONCLUIDA,
            "aprovada": cls.CONCLUIDA,
            "aprovado": cls.CONCLUIDA,
            "finalizada": cls.CONCLUIDA,
            "finalizado": cls.CONCLUIDA,
            "paga": cls.CONCLUIDA,
            "pago": cls.CONCLUIDA,
            "completed": cls.CONCLUIDA,
            "paid": cls.CONCLUIDA,
            "pendente": cls.PENDENTE,
            "aguardando": cls.PENDENTE,
            "em_aberto": cls.PENDENTE,
            "pending": cls.PENDENTE,
            "cancelada": cls.CANCELADA,
            "cancelado": cls.CANCELADA,
            "canceled": cls.CANCELADA,
            "cancelled": cls.CANCELADA,
            "reembolsada": cls.REEMBOLSADA,
            "reembolsado": cls.REEMBOLSADA,
            "estornada": cls.REEMBOLSADA,
            "estornado": cls.REEMBOLSADA,
            "refunded": cls.REEMBOLSADA,
        }
        if chave not in aliases:
            raise ValueError(f"Status desconhecido: '{valor.strip()}'.")
        return aliases[chave]


class CriterioRanking(str, Enum):
    """Critérios de ordenação para o ranking de produtos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"

    @classmethod
    def from_str(cls, valor: Union[str, CriterioRanking]) -> CriterioRanking:
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str) or not valor.strip():
            raise ValueError("Critério de ranking vazio.")
        chave = _remover_acentos(valor.strip().lower())
        if chave == "receita":
            return cls.RECEITA
        if chave == "quantidade":
            return cls.QUANTIDADE
        raise ValueError(
            f"Critério de ranking desconhecido: '{valor}'. Use 'receita' ou 'quantidade'."
        )


@dataclass(frozen=True)
class RegistroVenda:
    """Representa um registro válido de venda extraído do CSV."""

    id_transacao: str
    data_hora: datetime
    produto: str
    categoria: str
    quantidade: int
    preco_unitario: Decimal
    regiao: str
    status: StatusVenda

    @property
    def valor_total(self) -> Decimal:
        return self.preco_unitario * self.quantidade

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id_transacao": self.id_transacao,
            "data_hora": self.data_hora.isoformat(),
            "produto": self.produto,
            "categoria": self.categoria,
            "quantidade": self.quantidade,
            "preco_unitario": _decimal_para_float(self.preco_unitario),
            "valor_total": _decimal_para_float(self.valor_total),
            "regiao": self.regiao,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class ErroProcessamento:
    """Representa uma falha de validação ou leitura de linha CSV."""

    linha: int
    dados_brutos: Union[Tuple[str, ...], str]
    motivo: str

    def to_dict(self) -> Dict[str, Any]:
        dados = (
            list(self.dados_brutos)
            if isinstance(self.dados_brutos, tuple)
            else self.dados_brutos
        )
        return {
            "linha": self.linha,
            "dados_brutos": dados,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class QualidadeDados:
    """Sumário da qualidade de ingestão dos dados CSV."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: Tuple[ErroProcessamento, ...]

    @property
    def taxa_validade_pct(self) -> float:
        if self.linhas_processadas == 0:
            return 0.0
        pct = (Decimal(self.linhas_validas) / Decimal(self.linhas_processadas)) * _CEM
        return _decimal_para_float(pct)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "taxa_validade_pct": self.taxa_validade_pct,
            "erros": [erro.to_dict() for erro in self.erros],
        }


@dataclass(frozen=True)
class ResultadoCarga:
    """Resultado consolidado do carregamento de uma fonte CSV."""

    registros: Tuple[RegistroVenda, ...]
    qualidade: QualidadeDados


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas financeiras e operacionais consolidadas."""

    receita_total: Decimal
    quantidade_total: int
    numero_transacoes: int
    ticket_medio: Decimal

    def to_dict(self) -> Dict[str, Any]:
        return {
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total": self.quantidade_total,
            "numero_transacoes": self.numero_transacoes,
            "ticket_medio": _decimal_para_float(self.ticket_medio),
        }


@dataclass(frozen=True)
class MetricasGrupo:
    """Métricas agregadas para uma dimensão de agrupamento."""

    nome: str
    receita_total: Decimal
    quantidade_total: int
    numero_transacoes: int
    participacao_receita_pct: Decimal

    def to_dict(self) -> Dict[str, Any]:
        return {
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total": self.quantidade_total,
            "numero_transacoes": self.numero_transacoes,
            "participacao_receita_pct": _decimal_para_float(
                self.participacao_receita_pct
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

    def to_dict(self) -> Dict[str, Any]:
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total": self.quantidade_total,
            "numero_transacoes": self.numero_transacoes,
        }


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Representa o intervalo temporal solicitado e o efetivamente observado."""

    filtro_inicio: Optional[datetime]
    filtro_fim: Optional[datetime]
    data_minima_registros: Optional[datetime]
    data_maxima_registros: Optional[datetime]

    def to_dict(self) -> Dict[str, Optional[str]]:
        return {
            "filtro_inicio": (
                self.filtro_inicio.isoformat() if self.filtro_inicio else None
            ),
            "filtro_fim": self.filtro_fim.isoformat() if self.filtro_fim else None,
            "data_minima_registros": (
                self.data_minima_registros.isoformat()
                if self.data_minima_registros
                else None
            ),
            "data_maxima_registros": (
                self.data_maxima_registros.isoformat()
                if self.data_maxima_registros
                else None
            ),
        }


# ============================================================================
# Relatório Estruturado
# ============================================================================


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório completo de métricas, agrupamentos, rankings e qualidade."""

    periodo_analisado: PeriodoAnalisado
    filtros_aplicados: Dict[str, Any]
    metricas_gerais: MetricasGerais
    por_categoria: Dict[str, MetricasGrupo]
    por_regiao: Dict[str, MetricasGrupo]
    ranking_produtos_receita: Tuple[ItemRankingProduto, ...]
    ranking_produtos_quantidade: Tuple[ItemRankingProduto, ...]
    qualidade_dados: QualidadeDados

    def to_dict(self) -> Dict[str, Any]:
        return {
            "periodo_analisado": self.periodo_analisado.to_dict(),
            "filtros_aplicados": dict(self.filtros_aplicados),
            "metricas_gerais": self.metricas_gerais.to_dict(),
            "detalhamento_por_categoria": {
                nome: grupo.to_dict() for nome, grupo in self.por_categoria.items()
            },
            "detalhamento_por_regiao": {
                nome: grupo.to_dict() for nome, grupo in self.por_regiao.items()
            },
            "ranking_produtos": {
                "por_receita": [
                    item.to_dict() for item in self.ranking_produtos_receita
                ],
                "por_quantidade": [
                    item.to_dict() for item in self.ranking_produtos_quantidade
                ],
            },
            "qualidade_dados": self.qualidade_dados.to_dict(),
        }

    def to_json(self, indent: int = 2, ensure_ascii: bool = False) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=ensure_ascii)

    def to_text(self) -> str:
        linhas: List[str] = []
        separador = "=" * 72
        subseparador = "-" * 72

        linhas.append(separador)
        linhas.append("RELATÓRIO DE ANÁLISE DE VENDAS (CSV)")
        linhas.append(separador)

        linhas.append("\n[1] PERÍODO E FILTROS APLICADOS")
        linhas.append(subseparador)
        p = self.periodo_analisado
        linhas.append(
            f"Filtro Data Início   : {p.filtro_inicio.isoformat() if p.filtro_inicio else 'Não especificado'}"
        )
        linhas.append(
            f"Filtro Data Fim      : {p.filtro_fim.isoformat() if p.filtro_fim else 'Não especificado'}"
        )
        linhas.append(
            f"Primeira Venda       : {p.data_minima_registros.isoformat() if p.data_minima_registros else 'N/A'}"
        )
        linhas.append(
            f"Última Venda         : {p.data_maxima_registros.isoformat() if p.data_maxima_registros else 'N/A'}"
        )
        linhas.append(
            f"Categorias Filtradas : {', '.join(self.filtros_aplicados['categorias']) if self.filtros_aplicados.get('categorias') is not None else 'Todas'}"
        )
        linhas.append(
            f"Regiões Filtradas    : {', '.join(self.filtros_aplicados['regioes']) if self.filtros_aplicados.get('regioes') is not None else 'Todas'}"
        )
        linhas.append(
            f"Status Filtrados     : {', '.join(self.filtros_aplicados['statuses']) if self.filtros_aplicados.get('statuses') is not None else 'Todos'}"
        )

        linhas.append("\n[2] MÉTRICAS GERAIS")
        linhas.append(subseparador)
        mg = self.metricas_gerais
        linhas.append(f"Receita Total        : R$ {_arredondar_decimal(mg.receita_total):.2f}")
        linhas.append(f"Quantidade Vendida   : {mg.quantidade_total}")
        linhas.append(f"Transações Válidas   : {mg.numero_transacoes}")
        linhas.append(f"Ticket Médio         : R$ {_arredondar_decimal(mg.ticket_medio):.2f}")

        linhas.append("\n[3] DETALHAMENTO POR CATEGORIA")
        linhas.append(subseparador)
        self._formatar_grupos_texto(linhas, self.por_categoria)

        linhas.append("\n[4] DETALHAMENTO POR REGIÃO")
        linhas.append(subseparador)
        self._formatar_grupos_texto(linhas, self.por_regiao)

        linhas.append("\n[5] RANKING DE PRODUTOS (TOP POR RECEITA)")
        linhas.append(subseparador)
        self._formatar_ranking_texto(linhas, self.ranking_produtos_receita)

        linhas.append("\n[6] RANKING DE PRODUTOS (TOP POR QUANTIDADE)")
        linhas.append(subseparador)
        self._formatar_ranking_texto(linhas, self.ranking_produtos_quantidade)

        linhas.append("\n[7] SUMÁRIO DA QUALIDADE DOS DADOS")
        linhas.append(subseparador)
        qd = self.qualidade_dados
        linhas.append(f"Linhas Processadas   : {qd.linhas_processadas}")
        linhas.append(f"Linhas Válidas       : {qd.linhas_validas}")
        linhas.append(f"Linhas Inválidas     : {qd.linhas_invalidas}")
        linhas.append(f"Taxa de Validade     : {qd.taxa_validade_pct:.2f}%")
        if qd.erros:
            linhas.append("Detalhamento dos Erros:")
            for erro in qd.erros:
                bruto = (
                    " | ".join(erro.dados_brutos)
                    if isinstance(erro.dados_brutos, tuple)
                    else erro.dados_brutos
                )
                linhas.append(
                    f"  - Linha {erro.linha}: [{bruto}] -> Motivo: {erro.motivo}"
                )
        else:
            linhas.append("Detalhamento dos Erros: Nenhum erro registrado.")

        linhas.append(separador)
        return "\n".join(linhas)

    @staticmethod
    def _formatar_grupos_texto(
        linhas: List[str],
        grupos: Dict[str, MetricasGrupo],
    ) -> None:
        if not grupos:
            linhas.append("Nenhum registro encontrado para os critérios selecionados.")
            return
        for nome, g in grupos.items():
            linhas.append(
                f"  - {nome:<18} | Receita: R$ {_arredondar_decimal(g.receita_total):>10.2f} "
                f"({_arredondar_decimal(g.participacao_receita_pct):>5.2f}%) | "
                f"Qtd: {g.quantidade_total:>5} | Transações: {g.numero_transacoes:>4}"
            )

    @staticmethod
    def _formatar_ranking_texto(
        linhas: List[str],
        ranking: Tuple[ItemRankingProduto, ...],
    ) -> None:
        if not ranking:
            linhas.append("Nenhum produto encontrado para os critérios selecionados.")
            return
        for item in ranking:
            linhas.append(
                f"  #{item.posicao:<2} {item.produto:<22} | "
                f"Receita: R$ {_arredondar_decimal(item.receita_total):>10.2f} | "
                f"Qtd: {item.quantidade_total:>5} | Transações: {item.numero_transacoes:>4}"
            )

    def __str__(self) -> str:
        return self.to_text()


# ============================================================================
# Leitor e Validador de CSV
# ============================================================================


class LeitorVendasCSV:
    """Responsável pela leitura resiliente e validação de registros CSV."""

    _ALIASES_CAMPOS: Dict[str, str] = {
        "id_transacao": "id_transacao",
        "transacao_id": "id_transacao",
        "id": "id_transacao",
        "identificador": "id_transacao",
        "identificador_transacao": "id_transacao",
        "transaction_id": "id_transacao",
        "data_hora": "data_hora",
        "data": "data_hora",
        "data_venda": "data_hora",
        "timestamp": "data_hora",
        "datetime": "data_hora",
        "produto": "produto",
        "nome_produto": "produto",
        "item": "produto",
        "product": "produto",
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
        "uf": "regiao",
        "estado": "regiao",
        "status": "status",
        "status_venda": "status",
        "situacao": "status",
    }

    _CAMPOS_OBRIGATORIOS: Tuple[str, ...] = (
        "id_transacao",
        "data_hora",
        "produto",
        "categoria",
        "quantidade",
        "preco_unitario",
        "regiao",
        "status",
    )

    def carregar_arquivo(
        self,
        caminho: Union[str, Path],
        encoding: str = "utf-8",
        delimiter: str = ",",
    ) -> ResultadoCarga:
        caminho_path = Path(caminho)
        try:
            with caminho_path.open(mode="r", encoding=encoding, newline="") as arquivo:
                return self.carregar_fluxo(arquivo, delimiter=delimiter)
        except OSError as exc:
            raise ErroLeituraArquivoError(
                f"Falha ao abrir arquivo CSV '{caminho_path}': {exc}"
            ) from exc
        except UnicodeDecodeError as exc:
            raise ErroLeituraArquivoError(
                f"Falha de codificação ({encoding}) ao ler '{caminho_path}': {exc}"
            ) from exc

    def carregar_texto(
        self,
        conteudo: str,
        delimiter: str = ",",
    ) -> ResultadoCarga:
        if not isinstance(conteudo, str):
            raise FormatoCSVInvalidoError("O conteúdo CSV deve ser uma string.")
        fluxo = io.StringIO(conteudo, newline="")
        return self.carregar_fluxo(fluxo, delimiter=delimiter)

    def carregar_fluxo(
        self,
        fluxo: TextIO,
        delimiter: str = ",",
    ) -> ResultadoCarga:
        if not isinstance(delimiter, str) or len(delimiter) != 1:
            raise FormatoCSVInvalidoError(
                "O delimitador CSV deve ser uma string de exatamente 1 caractere."
            )

        leitor = csv.reader(fluxo, delimiter=delimiter)
        cabecalho_bruto = self._ler_cabecalho(leitor)
        mapa_colunas = self._mapear_cabecalho(cabecalho_bruto)
        total_colunas_cabecalho = len(cabecalho_bruto)

        registros: List[RegistroVenda] = []
        erros: List[ErroProcessamento] = []
        linhas_processadas = 0

        while True:
            linha_anterior = leitor.line_num
            try:
                linha = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                linhas_processadas += 1
                erros.append(
                    ErroProcessamento(
                        linha=linha_anterior + 1,
                        dados_brutos="",
                        motivo=f"Linha CSV corrompida: {exc}",
                    )
                )
                continue

            linhas_processadas += 1
            numero_linha = leitor.line_num
            try:
                registro = self._processar_linha(
                    linha=linha,
                    mapa_colunas=mapa_colunas,
                    total_colunas_esperado=total_colunas_cabecalho,
                )
                registros.append(registro)
            except RegistroVendaInvalidoError as exc:
                erros.append(
                    ErroProcessamento(
                        linha=numero_linha,
                        dados_brutos=tuple(linha),
                        motivo=str(exc),
                    )
                )

        qualidade = QualidadeDados(
            linhas_processadas=linhas_processadas,
            linhas_validas=len(registros),
            linhas_invalidas=len(erros),
            erros=tuple(erros),
        )
        return ResultadoCarga(registros=tuple(registros), qualidade=qualidade)

    @staticmethod
    def _ler_cabecalho(leitor: Any) -> List[str]:
        while True:
            try:
                linha = next(leitor)
            except StopIteration as exc:
                raise FormatoCSVInvalidoError(
                    "Fonte CSV vazia: cabeçalho não encontrado."
                ) from exc
            except csv.Error as exc:
                raise FormatoCSVInvalidoError(
                    f"Erro estrutural ao ler cabeçalho CSV: {exc}"
                ) from exc

            if linha and any(celula.strip() for celula in linha):
                return linha

    def _mapear_cabecalho(self, cabecalho_bruto: List[str]) -> Dict[str, int]:
        mapa: Dict[str, int] = {}
        for indice, coluna in enumerate(cabecalho_bruto):
            chave_normalizada = _normalizar_chave_cabecalho(coluna)
            campo_canonico = self._ALIASES_CAMPOS.get(chave_normalizada)
            if campo_canonico is None:
                continue
            if campo_canonico in mapa:
                raise FormatoCSVInvalidoError(
                    f"Coluna duplicada no cabeçalho CSV para o campo '{campo_canonico}'."
                )
            mapa[campo_canonico] = indice

        faltantes = [
            campo for campo in self._CAMPOS_OBRIGATORIOS if campo not in mapa
        ]
        if faltantes:
            raise FormatoCSVInvalidoError(
                "Cabeçalho CSV inválido. Colunas obrigatórias ausentes: "
                + ", ".join(faltantes)
                + "."
            )
        return mapa

    def _processar_linha(
        self,
        linha: List[str],
        mapa_colunas: Dict[str, int],
        total_colunas_esperado: int,
    ) -> RegistroVenda:
        qtd_colunas = len(linha)
        if qtd_colunas < total_colunas_esperado:
            raise RegistroVendaInvalidoError(
                f"Colunas faltantes: esperado {total_colunas_esperado}, encontrado {qtd_colunas}."
            )
        if qtd_colunas > total_colunas_esperado:
            raise RegistroVendaInvalidoError(
                f"Colunas extras: esperado {total_colunas_esperado}, encontrado {qtd_colunas}."
            )

        erros_campos: List[str] = []

        id_transacao = self._coletar_validacao(
            lambda: _validar_texto_obrigatorio(
                linha[mapa_colunas["id_transacao"]], "id_transacao"
            ),
            erros_campos,
        )
        data_hora = self._coletar_validacao(
            lambda: _parsear_data_hora(linha[mapa_colunas["data_hora"]]),
            erros_campos,
        )
        produto = self._coletar_validacao(
            lambda: _validar_texto_obrigatorio(
                linha[mapa_colunas["produto"]], "produto"
            ),
            erros_campos,
        )
        categoria = self._coletar_validacao(
            lambda: _validar_texto_obrigatorio(
                linha[mapa_colunas["categoria"]], "categoria"
            ),
            erros_campos,
        )
        quantidade = self._coletar_validacao(
            lambda: _parsear_inteiro_positivo(
                linha[mapa_colunas["quantidade"]], "quantidade"
            ),
            erros_campos,
        )
        preco_unitario = self._coletar_validacao(
            lambda: _parsear_decimal_positivo(
                linha[mapa_colunas["preco_unitario"]], "preco_unitario"
            ),
            erros_campos,
        )
        regiao = self._coletar_validacao(
            lambda: _validar_texto_obrigatorio(
                linha[mapa_colunas["regiao"]], "regiao"
            ),
            erros_campos,
        )
        status = self._coletar_validacao(
            lambda: StatusVenda.from_str(linha[mapa_colunas["status"]]),
            erros_campos,
        )

        if erros_campos:
            raise RegistroVendaInvalidoError("; ".join(erros_campos))

        assert id_transacao is not None
        assert data_hora is not None
        assert produto is not None
        assert categoria is not None
        assert quantidade is not None
        assert preco_unitario is not None
        assert regiao is not None
        assert status is not None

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

    @staticmethod
    def _coletar_validacao(
        validador: Callable[[], Any],
        erros: List[str],
    ) -> Any:
        try:
            return validador()
        except ValueError as exc:
            erros.append(str(exc))
            return None


# ============================================================================
# Analisador de Vendas (Filtragem, Agregação e Geração de Relatórios)
# ============================================================================


class AnalisadorVendas:
    """Orquestra carga, filtragem, cálculo de métricas e emissão de relatórios."""

    def __init__(self, leitor: Optional[LeitorVendasCSV] = None) -> None:
        self._leitor = leitor or LeitorVendasCSV()
        self._registros: Tuple[RegistroVenda, ...] = ()
        self._qualidade_dados: Optional[QualidadeDados] = None

    @property
    def registros(self) -> Tuple[RegistroVenda, ...]:
        self._garantir_dados_carregados()
        return self._registros

    @property
    def qualidade_dados(self) -> QualidadeDados:
        self._garantir_dados_carregados()
        assert self._qualidade_dados is not None
        return self._qualidade_dados

    @property
    def erros(self) -> Tuple[ErroProcessamento, ...]:
        return self.qualidade_dados.erros

    def carregar_arquivo(
        self,
        caminho: Union[str, Path],
        encoding: str = "utf-8",
        delimiter: str = ",",
    ) -> QualidadeDados:
        resultado = self._leitor.carregar_arquivo(
            caminho=caminho,
            encoding=encoding,
            delimiter=delimiter,
        )
        self._registros = resultado.registros
        self._qualidade_dados = resultado.qualidade
        return resultado.qualidade

    def carregar_texto(
        self,
        conteudo_csv: str,
        delimiter: str = ",",
    ) -> QualidadeDados:
        resultado = self._leitor.carregar_texto(
            conteudo=conteudo_csv,
            delimiter=delimiter,
        )
        self._registros = resultado.registros
        self._qualidade_dados = resultado.qualidade
        return resultado.qualidade

    def filtrar(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[Union[str, Iterable[str]]] = None,
        regiao: Optional[Union[str, Iterable[str]]] = None,
        status: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]] = None,
    ) -> List[RegistroVenda]:
        self._garantir_dados_carregados()

        dt_inicio = self._normalizar_limite_data(data_inicio, fim_do_dia=False)
        dt_fim = self._normalizar_limite_data(data_fim, fim_do_dia=True)
        if dt_inicio is not None and dt_fim is not None and dt_inicio > dt_fim:
            raise FiltroInvalidoError(
                "A data de início não pode ser posterior à data de fim."
            )

        categorias = self._normalizar_filtro_texto(categoria, "categoria")
        regioes = self._normalizar_filtro_texto(regiao, "regiao")
        statuses = self._normalizar_filtro_status(status)

        filtrados: List[RegistroVenda] = []
        for reg in self._registros:
            if dt_inicio is not None and reg.data_hora < dt_inicio:
                continue
            if dt_fim is not None and reg.data_hora > dt_fim:
                continue
            if categorias is not None and reg.categoria.casefold() not in categorias:
                continue
            if regioes is not None and reg.regiao.casefold() not in regioes:
                continue
            if statuses is not None and reg.status not in statuses:
                continue
            filtrados.append(reg)
        return filtrados

    def calcular_metricas(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
    ) -> MetricasGerais:
        alvo = self._resolver_registros_alvo(registros)
        receita_total = sum((r.valor_total for r in alvo), Decimal("0"))
        quantidade_total = sum(r.quantidade for r in alvo)
        numero_transacoes = len(alvo)
        ticket_medio = (
            _arredondar_decimal(receita_total / Decimal(numero_transacoes))
            if numero_transacoes > 0
            else Decimal("0.00")
        )
        return MetricasGerais(
            receita_total=receita_total,
            quantidade_total=quantidade_total,
            numero_transacoes=numero_transacoes,
            ticket_medio=ticket_medio,
        )

    def agregar_por_categoria(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
    ) -> Dict[str, MetricasGrupo]:
        alvo = self._resolver_registros_alvo(registros)
        return self._agregar_por_dimensao(alvo, lambda r: r.categoria)

    def agregar_por_regiao(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
    ) -> Dict[str, MetricasGrupo]:
        alvo = self._resolver_registros_alvo(registros)
        return self._agregar_por_dimensao(alvo, lambda r: r.regiao)

    def ranquear_produtos(
        self,
        registros: Optional[Sequence[RegistroVenda]] = None,
        top_n: int = 5,
        criterio: Union[str, CriterioRanking] = CriterioRanking.RECEITA,
    ) -> List[ItemRankingProduto]:
        if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n <= 0:
            raise FiltroInvalidoError("O parâmetro 'top_n' deve ser um inteiro positivo.")
        try:
            criterio_enum = CriterioRanking.from_str(criterio)
        except ValueError as exc:
            raise FiltroInvalidoError(str(exc)) from exc

        alvo = self._resolver_registros_alvo(registros)
        acumulado = self._acumular_por_chave(alvo, lambda r: r.produto)

        ordenados = sorted(
            acumulado.items(),
            key=lambda par: (
                (-par[1]["receita"], -par[1]["quantidade"], par[0].casefold())
                if criterio_enum is CriterioRanking.RECEITA
                else (-par[1]["quantidade"], -par[1]["receita"], par[0].casefold())
            ),
        )

        return [
            ItemRankingProduto(
                posicao=idx,
                produto=nome,
                receita_total=dados["receita"],
                quantidade_total=dados["quantidade"],
                numero_transacoes=dados["transacoes"],
            )
            for idx, (nome, dados) in enumerate(ordenados[:top_n], start=1)
        ]

    def gerar_relatorio(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[Union[str, Iterable[str]]] = None,
        regiao: Optional[Union[str, Iterable[str]]] = None,
        status: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]] = None,
        top_n: int = 5,
    ) -> RelatorioVendas:
        self._garantir_dados_carregados()
        if isinstance(top_n, bool) or not isinstance(top_n, int) or top_n <= 0:
            raise FiltroInvalidoError("O parâmetro 'top_n' deve ser um inteiro positivo.")

        dt_inicio = self._normalizar_limite_data(data_inicio, fim_do_dia=False)
        dt_fim = self._normalizar_limite_data(data_fim, fim_do_dia=True)
        filtrados = self.filtrar(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )

        datas = [r.data_hora for r in filtrados]
        periodo = PeriodoAnalisado(
            filtro_inicio=dt_inicio,
            filtro_fim=dt_fim,
            data_minima_registros=min(datas) if datas else None,
            data_maxima_registros=max(datas) if datas else None,
        )

        cats_norm = self._normalizar_filtro_texto(categoria, "categoria")
        regs_norm = self._normalizar_filtro_texto(regiao, "regiao")
        stats_norm = self._normalizar_filtro_status(status)

        filtros_aplicados: Dict[str, Any] = {
            "categorias": sorted(cats_norm) if cats_norm is not None else None,
            "regioes": sorted(regs_norm) if regs_norm is not None else None,
            "statuses": (
                sorted(s.value for s in stats_norm) if stats_norm is not None else None
            ),
        }

        return RelatorioVendas(
            periodo_analisado=periodo,
            filtros_aplicados=filtros_aplicados,
            metricas_gerais=self.calcular_metricas(filtrados),
            por_categoria=self.agregar_por_categoria(filtrados),
            por_regiao=self.agregar_por_regiao(filtrados),
            ranking_produtos_receita=tuple(
                self.ranquear_produtos(
                    filtrados, top_n=top_n, criterio=CriterioRanking.RECEITA
                )
            ),
            ranking_produtos_quantidade=tuple(
                self.ranquear_produtos(
                    filtrados, top_n=top_n, criterio=CriterioRanking.QUANTIDADE
                )
            ),
            qualidade_dados=self.qualidade_dados,
        )

    def _garantir_dados_carregados(self) -> None:
        if self._qualidade_dados is None:
            raise DadosNaoCarregadosError(
                "Nenhum dado CSV foi carregado. Utilize 'carregar_arquivo' ou 'carregar_texto' primeiro."
            )

    def _resolver_registros_alvo(
        self,
        registros: Optional[Sequence[RegistroVenda]],
    ) -> Sequence[RegistroVenda]:
        if registros is None:
            self._garantir_dados_carregados()
            return self._registros
        return registros

    @staticmethod
    def _acumular_por_chave(
        registros: Sequence[RegistroVenda],
        extrator_chave: Callable[[RegistroVenda], str],
    ) -> Dict[str, Dict[str, Any]]:
        acumulado: Dict[str, Dict[str, Any]] = {}
        for reg in registros:
            chave = extrator_chave(reg)
            if chave not in acumulado:
                acumulado[chave] = {
                    "receita": Decimal("0"),
                    "quantidade": 0,
                    "transacoes": 0,
                }
            acumulado[chave]["receita"] += reg.valor_total
            acumulado[chave]["quantidade"] += reg.quantidade
            acumulado[chave]["transacoes"] += 1
        return acumulado

    def _agregar_por_dimensao(
        self,
        registros: Sequence[RegistroVenda],
        extrator_chave: Callable[[RegistroVenda], str],
    ) -> Dict[str, MetricasGrupo]:
        acumulado = self._acumular_por_chave(registros, extrator_chave)
        receita_global = sum(
            (dados["receita"] for dados in acumulado.values()),
            Decimal("0"),
        )

        ordenados = sorted(
            acumulado.items(),
            key=lambda par: (
                -par[1]["receita"],
                -par[1]["quantidade"],
                par[0].casefold(),
            ),
        )

        resultado: Dict[str, MetricasGrupo] = {}
        for nome, dados in ordenados:
            participacao = (
                _arredondar_decimal((dados["receita"] / receita_global) * _CEM)
                if receita_global > Decimal("0")
                else Decimal("0.00")
            )
            resultado[nome] = MetricasGrupo(
                nome=nome,
                receita_total=dados["receita"],
                quantidade_total=dados["quantidade"],
                numero_transacoes=dados["transacoes"],
                participacao_receita_pct=participacao,
            )
        return resultado

    @staticmethod
    def _normalizar_limite_data(
        valor: Optional[Union[datetime, date, str]],
        fim_do_dia: bool,
    ) -> Optional[datetime]:
        if valor is None:
            return None
        if isinstance(valor, datetime):
            return _normalizar_datetime_naive(valor)
        if isinstance(valor, date):
            return datetime.combine(valor, time.max if fim_do_dia else time.min)
        if isinstance(valor, str):
            try:
                return _parsear_data_hora(
                    valor, fim_do_dia_se_apenas_data=fim_do_dia
                )
            except ValueError as exc:
                raise FiltroInvalidoError(str(exc)) from exc
        raise FiltroInvalidoError(
            f"Tipo inválido para filtro de data: {type(valor).__name__}."
        )

    @staticmethod
    def _normalizar_filtro_texto(
        valor: Optional[Union[str, Iterable[str]]],
        nome_campo: str,
    ) -> Optional[Set[str]]:
        if valor is None:
            return None
        if isinstance(valor, str):
            limpo = valor.strip().casefold()
            if not limpo:
                raise FiltroInvalidoError(
                    f"O filtro '{nome_campo}' não pode ser uma string vazia."
                )
            return {limpo}
        if isinstance(valor, Iterable):
            itens: Set[str] = set()
            for item in valor:
                if not isinstance(item, str) or not item.strip():
                    raise FiltroInvalidoError(
                        f"Todos os itens do filtro '{nome_campo}' devem ser strings não vazias."
                    )
                itens.add(item.strip().casefold())
            return itens
        raise FiltroInvalidoError(
            f"Tipo inválido para o filtro '{nome_campo}': {type(valor).__name__}."
        )

    @staticmethod
    def _normalizar_filtro_status(
        valor: Optional[Union[StatusVenda, str, Iterable[Union[StatusVenda, str]]]],
    ) -> Optional[Set[StatusVenda]]:
        if valor is None:
            return None
        if isinstance(valor, (StatusVenda, str)):
            try:
                return {
                    valor
                    if isinstance(valor, StatusVenda)
                    else StatusVenda.from_str(valor)
                }
            except ValueError as exc:
                raise FiltroInvalidoError(str(exc)) from exc
        if isinstance(valor, Iterable):
            itens: Set[StatusVenda] = set()
            for item in valor:
                if isinstance(item, StatusVenda):
                    itens.add(item)
                elif isinstance(item, str):
                    try:
                        itens.add(StatusVenda.from_str(item))
                    except ValueError as exc:
                        raise FiltroInvalidoError(str(exc)) from exc
                else:
                    raise FiltroInvalidoError(
                        f"Item inválido no filtro 'status': {type(item).__name__}."
                    )
            return itens
        raise FiltroInvalidoError(
            f"Tipo inválido para o filtro 'status': {type(valor).__name__}."
        )


# ============================================================================
# Exemplo de Uso e Validação Rápida
# ============================================================================


if __name__ == "__main__":
    csv_exemplo = """id_transacao,data_hora,produto,categoria,quantidade,preco_unitario,regiao,status
TX-001,2026-01-10 09:15:00,Notebook Pro,Eletrônicos,2,4500.00,Sudeste,concluida
TX-002,2026-01-11 14:20:00,Mouse Sem Fio,Periféricos,5,120.50,Sul,concluida
TX-003,2026-01-12 18:45:00,Teclado Mecânico,Periféricos,3,350.00,Sudeste,pendente
TX-004,15/01/2026 11:00:00,Monitor 27",Eletrônicos,1,1800.00,Nordeste,concluida
TX-005,2026-01-20 16:30:00,Cadeira Ergonômica,Móveis,2,1250.00,Sudeste,cancelada
TX-006,2026-01-22 10:00:00,Mouse Sem Fio,Periféricos,10,120.50,Sudeste,concluida
TX-007,data-invalida,Cabo HDMI,Periféricos,2,45.00,Sul,concluida
TX-008,2026-01-23 12:00:00,,Eletrônicos,1,999.00,Norte,concluida
TX-009,2026-01-24 13:00:00,Webcam HD,Periféricos,0,299.90,Sul,concluida
TX-010,2026-01-25 15:00:00,Headset,Periféricos,abc,-50.00,Centro-Oeste,desconhecido
TX-011,2026-01-26 16:00:00,Coluna Faltante,Eletrônicos,1
TX-012,2026-01-27 17:00:00,SSD 1TB,Eletrônicos,2,420.00,Sul,concluida,extra
"""

    analisador = AnalisadorVendas()
    analisador.carregar_texto(csv_exemplo)

    relatorio = analisador.gerar_relatorio(
        data_inicio="2026-01-01",
        data_fim="2026-01-31",
        status=StatusVenda.CONCLUIDA,
        top_n=3,
    )

    print(relatorio.to_text())
    print("\n--- SAÍDA JSON ---")
    print(relatorio.to_json())
