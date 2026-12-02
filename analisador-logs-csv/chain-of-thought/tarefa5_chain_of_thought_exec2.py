from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Optional, Sequence, TextIO, Union


# ==============================================================================
# Exceções Personalizadas
# ==============================================================================


class AnalisadorVendasError(Exception):
    """Exceção base para erros do analisador de vendas CSV."""


class ArquivoCSVError(AnalisadorVendasError):
    """Erro relacionado ao acesso, leitura ou codificação de arquivo CSV."""


class FormatoCSVInvalidoError(AnalisadorVendasError):
    """Erro estrutural no CSV (cabeçalho ausente, vazio ou colunas inválidas)."""


class FiltroInvalidoError(AnalisadorVendasError):
    """Erro nos parâmetros fornecidos para filtragem ou ranqueamento."""


class DadosNaoCarregadosError(AnalisadorVendasError):
    """Operação solicitada antes do carregamento de um conjunto de dados."""


# ==============================================================================
# Utilitários Internos
# ==============================================================================


_PADRAO_INTEIRO_ASCII = re.compile(r"^[+-]?[0-9]+$")
_CASAS_DECIMAIS_MOEDA = Decimal("0.01")


def _normalizar_chave(texto: str) -> str:
    """Remove acentos, espaços extras e converte para minúsculas."""
    sem_acentos = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", texto.strip().lower())
        if not unicodedata.combining(caractere)
    )
    return re.sub(r"\s+", " ", sem_acentos)


def _arredondar_moeda(valor: Decimal) -> Decimal:
    """Arredonda um valor Decimal para duas casas decimais."""
    return valor.quantize(_CASAS_DECIMAIS_MOEDA, rounding=ROUND_HALF_UP)


def _formatar_moeda(valor: Decimal) -> str:
    """Formata um valor Decimal no padrão monetário brasileiro."""
    arredondado = _arredondar_moeda(valor)
    texto = f"{arredondado:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def _parse_data_hora_flexivel(texto: str) -> datetime:
    """Converte strings de data/hora ISO ou brasileiras em datetime UTC ingênuo."""
    valor = texto.strip()
    if not valor:
        raise ValueError("Data/hora vazia.")

    candidato_iso = f"{valor[:-1]}+00:00" if valor.endswith(("Z", "z")) else valor
    try:
        dt = datetime.fromisoformat(candidato_iso)
    except ValueError:
        dt = None
        formatos = (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d",
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d/%m/%Y",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d",
        )
        for formato in formatos:
            try:
                dt = datetime.strptime(valor, formato)
                break
            except ValueError:
                continue
        if dt is None:
            raise ValueError(f"Formato de data/hora inválido: '{texto}'.")

    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# ==============================================================================
# Enumerações e Modelos de Domínio
# ==============================================================================


class StatusVenda(str, Enum):
    """Estados válidos de uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    REEMBOLSADA = "reembolsada"

    @classmethod
    def from_str(cls, valor: str) -> StatusVenda:
        """Converte string normalizada para StatusVenda."""
        chave = _normalizar_chave(valor)
        mapa = {
            "concluida": cls.CONCLUIDA,
            "completed": cls.CONCLUIDA,
            "pendente": cls.PENDENTE,
            "pending": cls.PENDENTE,
            "cancelada": cls.CANCELADA,
            "canceled": cls.CANCELADA,
            "cancelled": cls.CANCELADA,
            "reembolsada": cls.REEMBOLSADA,
            "refunded": cls.REEMBOLSADA,
        }
        status = mapa.get(chave)
        if status is None:
            raise ValueError(f"Status de venda desconhecido: '{valor}'.")
        return status


class CriterioRanking(str, Enum):
    """Critérios de ordenação para o ranking de produtos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"


@dataclass(frozen=True)
class RegistroVenda:
    """Representa um registro de venda validado."""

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
        """Calcula o valor bruto total do registro."""
        return self.preco_unitario * self.quantidade


@dataclass(frozen=True)
class ErroLeitura:
    """Representa uma linha descartada durante o parsing do CSV."""

    numero_linha: int
    dados_brutos: tuple[str, ...]
    motivo: str

    def para_dict(self) -> dict[str, Any]:
        """Converte o erro para dicionário serializável."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": list(self.dados_brutos),
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class ResultadoLeitura:
    """Consolida registros válidos e falhas de validação de uma carga CSV."""

    registros: tuple[RegistroVenda, ...]
    erros: tuple[ErroLeitura, ...]

    @property
    def total_validos(self) -> int:
        return len(self.registros)

    @property
    def total_invalidos(self) -> int:
        return len(self.erros)

    @property
    def total_linhas_processadas(self) -> int:
        return self.total_validos + self.total_invalidos

    @property
    def taxa_aproveitamento(self) -> float:
        if self.total_linhas_processadas == 0:
            return 0.0
        return round((self.total_validos / self.total_linhas_processadas) * 100.0, 2)


@dataclass(frozen=True)
class CriteriosFiltro:
    """Critérios validados de filtragem de vendas."""

    data_inicio: Optional[datetime] = None
    data_fim: Optional[datetime] = None
    categoria: Optional[str] = None
    regiao: Optional[str] = None
    status: Optional[StatusVenda] = None

    def para_dict(self) -> dict[str, Any]:
        """Converte os critérios aplicados para dicionário serializável."""
        return {
            "data_inicio": self.data_inicio.isoformat() if self.data_inicio else None,
            "data_fim": self.data_fim.isoformat() if self.data_fim else None,
            "categoria": self.categoria,
            "regiao": self.regiao,
            "status": self.status.value if self.status else None,
        }


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas consolidadas de um conjunto de vendas."""

    receita_total: Decimal
    quantidade_total_itens: int
    numero_transacoes_validas: int
    ticket_medio: Decimal

    def para_dict(self) -> dict[str, Any]:
        """Converte métricas gerais para dicionário serializável."""
        return {
            "receita_total": float(_arredondar_moeda(self.receita_total)),
            "quantidade_total_itens": self.quantidade_total_itens,
            "numero_transacoes_validas": self.numero_transacoes_validas,
            "ticket_medio": float(_arredondar_moeda(self.ticket_medio)),
        }


@dataclass(frozen=True)
class MetricasAgrupadas:
    """Métricas consolidadas associadas a uma chave de agrupamento."""

    nome: str
    receita_total: Decimal
    quantidade_total: int
    numero_transacoes: int
    ticket_medio: Decimal

    def para_dict(self) -> dict[str, Any]:
        """Converte métricas agrupadas para dicionário serializável."""
        return {
            "nome": self.nome,
            "receita_total": float(_arredondar_moeda(self.receita_total)),
            "quantidade_total": self.quantidade_total,
            "numero_transacoes": self.numero_transacoes,
            "ticket_medio": float(_arredondar_moeda(self.ticket_medio)),
        }


# ==============================================================================
# Validação e Leitura de CSV
# ==============================================================================


class ValidadorRegistro:
    """Responsável por mapear cabeçalhos e validar linhas de vendas."""

    COLUNAS_OBRIGATORIAS: tuple[str, ...] = (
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
        "transacao_id": "id_transacao",
        "transaction_id": "id_transacao",
        "data_hora": "data_hora",
        "data": "data_hora",
        "datetime": "data_hora",
        "timestamp": "data_hora",
        "date": "data_hora",
        "produto": "produto",
        "product": "produto",
        "item": "produto",
        "categoria": "categoria",
        "category": "categoria",
        "quantidade": "quantidade",
        "qtd": "quantidade",
        "qtde": "quantidade",
        "quantity": "quantidade",
        "qty": "quantidade",
        "preco_unitario": "preco_unitario",
        "preco": "preco_unitario",
        "valor_unitario": "preco_unitario",
        "unit_price": "preco_unitario",
        "price": "preco_unitario",
        "regiao": "regiao",
        "region": "regiao",
        "status": "status",
        "situacao": "status",
        "status_venda": "status",
    }

    def mapear_cabecalho(self, cabecalho: Sequence[str]) -> dict[str, int]:
        """Valida o cabeçalho do CSV e retorna o índice de cada coluna obrigatória."""
        if not cabecalho or all(not celula.strip() for celula in cabecalho):
            raise FormatoCSVInvalidoError("Cabeçalho CSV ausente ou vazio.")

        indices: dict[str, int] = {}
        for idx, nome_bruto in enumerate(cabecalho):
            chave_normalizada = _normalizar_chave(nome_bruto).replace(" ", "_")
            canonico = self._ALIASES_COLUNAS.get(chave_normalizada)
            if canonico is None:
                continue
            if canonico in indices:
                raise FormatoCSVInvalidoError(
                    f"Coluna duplicada no cabeçalho para o campo '{canonico}'."
                )
            indices[canonico] = idx

        faltantes = [col for col in self.COLUNAS_OBRIGATORIAS if col not in indices]
        if faltantes:
            raise FormatoCSVInvalidoError(
                f"Colunas obrigatórias ausentes no cabeçalho: {', '.join(faltantes)}."
            )
        return indices

    def validar_linha(
        self,
        linha: Sequence[str],
        indices_colunas: dict[str, int],
        total_colunas_esperado: int,
    ) -> RegistroVenda:
        """Valida e converte uma linha do CSV em RegistroVenda."""
        if not linha:
            raise ValueError("Linha vazia.")
        if len(linha) != total_colunas_esperado:
            raise ValueError(
                f"Número de colunas inválido: esperado {total_colunas_esperado}, "
                f"obtido {len(linha)}."
            )

        id_transacao = self._validar_texto_obrigatorio(
            linha[indices_colunas["id_transacao"]], "id_transacao"
        )
        data_hora = _parse_data_hora_flexivel(linha[indices_colunas["data_hora"]])
        produto = self._validar_texto_obrigatorio(
            linha[indices_colunas["produto"]], "produto"
        )
        categoria = self._validar_texto_obrigatorio(
            linha[indices_colunas["categoria"]], "categoria"
        )
        quantidade = self._parse_inteiro_positivo(
            linha[indices_colunas["quantidade"]], "quantidade"
        )
        preco_unitario = self._parse_decimal_positivo(
            linha[indices_colunas["preco_unitario"]], "preco_unitario"
        )
        regiao = self._validar_texto_obrigatorio(
            linha[indices_colunas["regiao"]], "regiao"
        )
        status = StatusVenda.from_str(linha[indices_colunas["status"]])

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
    def _validar_texto_obrigatorio(valor: str, nome_campo: str) -> str:
        texto = valor.strip()
        if not texto:
            raise ValueError(f"Campo obrigatório '{nome_campo}' está vazio.")
        return texto

    @staticmethod
    def _parse_inteiro_positivo(valor: str, nome_campo: str) -> int:
        texto = valor.strip()
        if not _PADRAO_INTEIRO_ASCII.match(texto):
            raise ValueError(
                f"Valor inválido para '{nome_campo}': '{valor}' (esperado inteiro)."
            )
        numero = int(texto)
        if numero <= 0:
            raise ValueError(
                f"Valor inválido para '{nome_campo}': {numero} (deve ser maior que zero)."
            )
        return numero

    @staticmethod
    def _parse_decimal_positivo(valor: str, nome_campo: str) -> Decimal:
        texto = valor.strip()
        if not texto or "_" in texto:
            raise ValueError(
                f"Valor numérico inválido para '{nome_campo}': '{valor}'."
            )
        try:
            numero = Decimal(texto)
        except InvalidOperation as exc:
            raise ValueError(
                f"Valor numérico não conversível para '{nome_campo}': '{valor}'."
            ) from exc

        if not numero.is_finite():
            raise ValueError(
                f"Valor numérico não finito para '{nome_campo}': '{valor}'."
            )
        if numero <= 0:
            raise ValueError(
                f"Valor inválido para '{nome_campo}': {numero} (deve ser maior que zero)."
            )
        return numero


class LeitorVendasCSV:
    """Leitor resiliente de registros de vendas em CSV."""

    def __init__(
        self,
        delimitador: str = ",",
        validador: Optional[ValidadorRegistro] = None,
    ) -> None:
        if len(delimitador) != 1:
            raise FormatoCSVInvalidoError("O delimitador CSV deve ter exatamente 1 caractere.")
        self._delimitador = delimitador
        self._validador = validador or ValidadorRegistro()

    def carregar_arquivo(
        self,
        caminho: Union[str, Path],
        encoding: str = "utf-8-sig",
    ) -> ResultadoLeitura:
        """Carrega e valida registros a partir de um arquivo CSV em disco."""
        caminho_path = Path(caminho)
        if not caminho_path.exists():
            raise ArquivoCSVError(f"Arquivo não encontrado: '{caminho_path}'.")
        if not caminho_path.is_file():
            raise ArquivoCSVError(f"O caminho informado não é um arquivo: '{caminho_path}'.")

        try:
            with caminho_path.open("r", encoding=encoding, newline="") as arquivo:
                return self._ler_stream(arquivo)
        except UnicodeDecodeError as exc:
            raise ArquivoCSVError(
                f"Erro de codificação ao ler '{caminho_path}' com '{encoding}': {exc}"
            ) from exc
        except OSError as exc:
            raise ArquivoCSVError(f"Falha de leitura do arquivo '{caminho_path}': {exc}") from exc

    def carregar_texto(self, conteudo_csv: str) -> ResultadoLeitura:
        """Carrega e valida registros a partir de conteúdo textual CSV em memória."""
        if not isinstance(conteudo_csv, str) or not conteudo_csv.strip():
            raise FormatoCSVInvalidoError("Conteúdo textual CSV vazio.")

        texto_limpo = conteudo_csv.lstrip("\ufeff")
        with io.StringIO(texto_limpo, newline="") as stream:
            return self._ler_stream(stream)

    def _ler_stream(self, stream: TextIO) -> ResultadoLeitura:
        """Processa um fluxo textual CSV mantendo tolerância a falhas por linha."""
        leitor = csv.reader(stream, delimiter=self._delimitador)

        try:
            cabecalho = next(leitor)
        except StopIteration as exc:
            raise FormatoCSVInvalidoError("CSV vazio: cabeçalho ausente.") from exc
        except csv.Error as exc:
            raise FormatoCSVInvalidoError(f"Erro de sintaxe CSV no cabeçalho: {exc}") from exc

        indices_colunas = self._validador.mapear_cabecalho(cabecalho)
        total_colunas_cabecalho = len(cabecalho)

        registros: list[RegistroVenda] = []
        erros: list[ErroLeitura] = []

        while True:
            numero_linha = leitor.line_num + 1
            try:
                linha = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                erros.append(
                    ErroLeitura(
                        numero_linha=numero_linha,
                        dados_brutos=(),
                        motivo=f"Erro de sintaxe CSV: {exc}",
                    )
                )
                break

            try:
                registro = self._validador.validar_linha(
                    linha=linha,
                    indices_colunas=indices_colunas,
                    total_colunas_esperado=total_colunas_cabecalho,
                )
            except ValueError as exc:
                erros.append(
                    ErroLeitura(
                        numero_linha=numero_linha,
                        dados_brutos=tuple(linha),
                        motivo=str(exc),
                    )
                )
            else:
                registros.append(registro)

        return ResultadoLeitura(registros=tuple(registros), erros=tuple(erros))


# ==============================================================================
# Filtragem e Agregação de Métricas
# ==============================================================================


class FiltroVendas:
    """Valida critérios e filtra registros de vendas."""

    def normalizar_criterios(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[str] = None,
        regiao: Optional[str] = None,
        status: Optional[Union[StatusVenda, str]] = None,
    ) -> CriteriosFiltro:
        """Valida e normaliza parâmetros opcionais de filtragem."""
        dt_inicio = self._normalizar_limite_data(data_inicio, fim_do_dia=False)
        dt_fim = self._normalizar_limite_data(data_fim, fim_do_dia=True)

        if dt_inicio is not None and dt_fim is not None and dt_inicio > dt_fim:
            raise FiltroInvalidoError(
                "Intervalo de datas inválido: 'data_inicio' não pode ser posterior a 'data_fim'."
            )

        categoria_norm = self._normalizar_filtro_texto(categoria, "categoria")
        regiao_norm = self._normalizar_filtro_texto(regiao, "regiao")
        status_norm = self._normalizar_status(status)

        return CriteriosFiltro(
            data_inicio=dt_inicio,
            data_fim=dt_fim,
            categoria=categoria_norm,
            regiao=regiao_norm,
            status=status_norm,
        )

    def aplicar(
        self,
        registros: Iterable[RegistroVenda],
        criterios: CriteriosFiltro,
    ) -> tuple[RegistroVenda, ...]:
        """Retorna os registros que atendem a todos os critérios especificados."""
        cat_chave = _normalizar_chave(criterios.categoria) if criterios.categoria else None
        reg_chave = _normalizar_chave(criterios.regiao) if criterios.regiao else None

        resultado: list[RegistroVenda] = []
        for registro in registros:
            if criterios.data_inicio is not None and registro.data_hora < criterios.data_inicio:
                continue
            if criterios.data_fim is not None and registro.data_hora > criterios.data_fim:
                continue
            if cat_chave is not None and _normalizar_chave(registro.categoria) != cat_chave:
                continue
            if reg_chave is not None and _normalizar_chave(registro.regiao) != reg_chave:
                continue
            if criterios.status is not None and registro.status != criterios.status:
                continue
            resultado.append(registro)
        return tuple(resultado)

    @staticmethod
    def _normalizar_limite_data(
        valor: Optional[Union[datetime, date, str]],
        fim_do_dia: bool,
    ) -> Optional[datetime]:
        if valor is None:
            return None
        if isinstance(valor, datetime):
            if valor.tzinfo is not None:
                return valor.astimezone(timezone.utc).replace(tzinfo=None)
            return valor
        if isinstance(valor, date):
            return datetime.combine(valor, time.max if fim_do_dia else time.min)
        if isinstance(valor, str):
            try:
                dt = _parse_data_hora_flexivel(valor)
            except ValueError as exc:
                raise FiltroInvalidoError(str(exc)) from exc
            texto = valor.strip()
            if fim_do_dia and len(texto) <= 10 and " " not in texto and "T" not in texto:
                return datetime.combine(dt.date(), time.max)
            return dt
        raise FiltroInvalidoError(f"Tipo inválido para limite de data: {type(valor).__name__}.")

    @staticmethod
    def _normalizar_filtro_texto(valor: Optional[str], campo: str) -> Optional[str]:
        if valor is None:
            return None
        limpo = valor.strip()
        if not limpo:
            raise FiltroInvalidoError(f"O filtro '{campo}' não pode ser uma string vazia.")
        return limpo

    @staticmethod
    def _normalizar_status(valor: Optional[Union[StatusVenda, str]]) -> Optional[StatusVenda]:
        if valor is None:
            return None
        if isinstance(valor, StatusVenda):
            return valor
        if isinstance(valor, str):
            try:
                return StatusVenda.from_str(valor)
            except ValueError as exc:
                raise FiltroInvalidoError(str(exc)) from exc
        raise FiltroInvalidoError(f"Tipo inválido para filtro 'status': {type(valor).__name__}.")


class AgregadorMetricas:
    """Calcula métricas consolidadas, agrupamentos e rankings."""

    def calcular_metricas_gerais(
        self, registros: Sequence[RegistroVenda]
    ) -> MetricasGerais:
        """Calcula receita total, quantidade total, transações e ticket médio."""
        numero_transacoes = len(registros)
        if numero_transacoes == 0:
            return MetricasGerais(
                receita_total=Decimal("0.00"),
                quantidade_total_itens=0,
                numero_transacoes_validas=0,
                ticket_medio=Decimal("0.00"),
            )

        receita_total = sum((r.valor_total for r in registros), Decimal("0.00"))
        quantidade_total = sum(r.quantidade for r in registros)
        ticket_medio = receita_total / numero_transacoes

        return MetricasGerais(
            receita_total=_arredondar_moeda(receita_total),
            quantidade_total_itens=quantidade_total,
            numero_transacoes_validas=numero_transacoes,
            ticket_medio=_arredondar_moeda(ticket_medio),
        )

    def agregar_por_categoria(
        self, registros: Sequence[RegistroVenda]
    ) -> tuple[MetricasAgrupadas, ...]:
        """Agrupa receita e quantidade por categoria."""
        return self._agregar_por_chave(
            registros=registros,
            extrator_chave=lambda r: r.categoria,
            criterio=CriterioRanking.RECEITA,
        )

    def agregar_por_regiao(
        self, registros: Sequence[RegistroVenda]
    ) -> tuple[MetricasAgrupadas, ...]:
        """Agrupa receita e quantidade por região."""
        return self._agregar_por_chave(
            registros=registros,
            extrator_chave=lambda r: r.regiao,
            criterio=CriterioRanking.RECEITA,
        )

    def ranquear_produtos(
        self,
        registros: Sequence[RegistroVenda],
        top_n: int = 5,
        criterio: CriterioRanking = CriterioRanking.RECEITA,
    ) -> tuple[MetricasAgrupadas, ...]:
        """Gera o ranking top-N de produtos por receita ou quantidade."""
        if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1:
            raise FiltroInvalidoError("O parâmetro 'top_n' deve ser um inteiro >= 1.")

        agrupados = self._agregar_por_chave(
            registros=registros,
            extrator_chave=lambda r: r.produto,
            criterio=criterio,
        )
        return agrupados[:top_n]

    def _agregar_por_chave(
        self,
        registros: Sequence[RegistroVenda],
        extrator_chave: Callable[[RegistroVenda], str],
        criterio: CriterioRanking,
    ) -> tuple[MetricasAgrupadas, ...]:
        acumuladores: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "receita": Decimal("0.00"),
                "quantidade": 0,
                "transacoes": 0,
            }
        )

        for registro in registros:
            chave = extrator_chave(registro)
            balde = acumuladores[chave]
            balde["receita"] += registro.valor_total
            balde["quantidade"] += registro.quantidade
            balde["transacoes"] += 1

        metricas: list[MetricasAgrupadas] = []
        for nome, dados in acumuladores.items():
            receita = dados["receita"]
            transacoes = dados["transacoes"]
            ticket = receita / transacoes if transacoes > 0 else Decimal("0.00")
            metricas.append(
                MetricasAgrupadas(
                    nome=nome,
                    receita_total=_arredondar_moeda(receita),
                    quantidade_total=dados["quantidade"],
                    numero_transacoes=transacoes,
                    ticket_medio=_arredondar_moeda(ticket),
                )
            )

        if criterio == CriterioRanking.QUANTIDADE:
            metricas.sort(
                key=lambda m: (-m.quantidade_total, -m.receita_total, m.nome.lower())
            )
        else:
            metricas.sort(
                key=lambda m: (-m.receita_total, -m.quantidade_total, m.nome.lower())
            )
        return tuple(metricas)


# ==============================================================================
# Geração e Formatação de Relatório
# ==============================================================================


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado de análise de vendas e qualidade dos dados."""

    criterios_filtro: CriteriosFiltro
    periodo_efetivo_inicio: Optional[datetime]
    periodo_efetivo_fim: Optional[datetime]
    metricas_gerais: MetricasGerais
    por_categoria: tuple[MetricasAgrupadas, ...]
    por_regiao: tuple[MetricasAgrupadas, ...]
    top_n: int
    ranking_produtos_receita: tuple[MetricasAgrupadas, ...]
    ranking_produtos_quantidade: tuple[MetricasAgrupadas, ...]
    resultado_leitura: ResultadoLeitura

    def para_dict(self) -> dict[str, Any]:
        """Retorna a representação estruturada em dicionário compatível com JSON."""
        return {
            "periodo_analisado": {
                "solicitado": {
                    "data_inicio": (
                        self.criterios_filtro.data_inicio.isoformat()
                        if self.criterios_filtro.data_inicio
                        else None
                    ),
                    "data_fim": (
                        self.criterios_filtro.data_fim.isoformat()
                        if self.criterios_filtro.data_fim
                        else None
                    ),
                },
                "efetivo": {
                    "data_inicio": (
                        self.periodo_efetivo_inicio.isoformat()
                        if self.periodo_efetivo_inicio
                        else None
                    ),
                    "data_fim": (
                        self.periodo_efetivo_fim.isoformat()
                        if self.periodo_efetivo_fim
                        else None
                    ),
                },
            },
            "filtros_aplicados": self.criterios_filtro.para_dict(),
            "metricas_gerais": self.metricas_gerais.para_dict(),
            "por_categoria": [item.para_dict() for item in self.por_categoria],
            "por_regiao": [item.para_dict() for item in self.por_regiao],
            "ranking_produtos": {
                "top_n": self.top_n,
                "por_receita": [
                    item.para_dict() for item in self.ranking_produtos_receita
                ],
                "por_quantidade": [
                    item.para_dict() for item in self.ranking_produtos_quantidade
                ],
            },
            "qualidade_dados": {
                "linhas_processadas": self.resultado_leitura.total_linhas_processadas,
                "linhas_validas": self.resultado_leitura.total_validos,
                "linhas_invalidas": self.resultado_leitura.total_invalidos,
                "taxa_aproveitamento_percentual": self.resultado_leitura.taxa_aproveitamento,
                "erros": [erro.para_dict() for erro in self.resultado_leitura.erros],
            },
        }

    def para_json(self, indent: int = 2) -> str:
        """Serializa o relatório em formato JSON."""
        return json.dumps(self.para_dict(), ensure_ascii=False, indent=indent)

    def para_texto(self) -> str:
        """Produz representação textual legível do relatório."""
        linhas: list[str] = [
            "=" * 72,
            "RELATÓRIO DE ANÁLISE DE VENDAS",
            "=" * 72,
            "",
            "[1] PERÍODO ANALISADO E FILTROS",
            f"  - Período solicitado : {self._formatar_intervalo(self.criterios_filtro.data_inicio, self.criterios_filtro.data_fim)}",
            f"  - Período efetivo    : {self._formatar_intervalo(self.periodo_efetivo_inicio, self.periodo_efetivo_fim)}",
            f"  - Categoria          : {self.criterios_filtro.categoria or 'Todas'}",
            f"  - Região             : {self.criterios_filtro.regiao or 'Todas'}",
            f"  - Status             : {self.criterios_filtro.status.value if self.criterios_filtro.status else 'Todos'}",
            "",
            "[2] MÉTRICAS GERAIS (DADOS FILTRADOS)",
            f"  - Receita Total            : {_formatar_moeda(self.metricas_gerais.receita_total)}",
            f"  - Quantidade de Itens      : {self.metricas_gerais.quantidade_total_itens}",
            f"  - Transações Válidas       : {self.metricas_gerais.numero_transacoes_validas}",
            f"  - Ticket Médio             : {_formatar_moeda(self.metricas_gerais.ticket_medio)}",
        ]

        linhas.extend(self._formatar_secao_agrupada("[3] DETALHAMENTO POR CATEGORIA", self.por_categoria))
        linhas.extend(self._formatar_secao_agrupada("[4] DETALHAMENTO POR REGIÃO", self.por_regiao))
        linhas.extend(
            self._formatar_secao_agrupada(
                f"[5] RANKING DE PRODUTOS - TOP {self.top_n} POR RECEITA",
                self.ranking_produtos_receita,
                numerar=True,
            )
        )
        linhas.extend(
            self._formatar_secao_agrupada(
                f"[6] RANKING DE PRODUTOS - TOP {self.top_n} POR QUANTIDADE",
                self.ranking_produtos_quantidade,
                numerar=True,
            )
        )
        linhas.extend(self._formatar_secao_qualidade())
        linhas.append("=" * 72)
        return "\n".join(linhas)

    def __str__(self) -> str:
        return self.para_texto()

    @staticmethod
    def _formatar_intervalo(
        inicio: Optional[datetime], fim: Optional[datetime]
    ) -> str:
        if inicio is None and fim is None:
            return "Sem restrição (todos os registros)"
        str_inicio = inicio.strftime("%d/%m/%Y %H:%M:%S") if inicio else "Início aberto"
        str_fim = fim.strftime("%d/%m/%Y %H:%M:%S") if fim else "Fim aberto"
        return f"{str_inicio} até {str_fim}"

    @staticmethod
    def _formatar_secao_agrupada(
        titulo: str,
        itens: Sequence[MetricasAgrupadas],
        numerar: bool = False,
    ) -> list[str]:
        secao = ["", titulo]
        if not itens:
            secao.append("  (Nenhum registro encontrado para este agrupamento)")
            return secao

        for idx, item in enumerate(itens, start=1):
            prefixo = f"{idx}. " if numerar else "- "
            secao.append(
                f"  {prefixo}{item.nome:<22} | "
                f"Receita: {_formatar_moeda(item.receita_total):<14} | "
                f"Qtd: {item.quantidade_total:<5} | "
                f"Transações: {item.numero_transacoes:<4} | "
                f"Ticket Médio: {_formatar_moeda(item.ticket_medio)}"
            )
        return secao

    def _formatar_secao_qualidade(self) -> list[str]:
        rl = self.resultado_leitura
        secao = [
            "",
            "[7] QUALIDADE DOS DADOS (LEITURA CSV)",
            f"  - Linhas processadas       : {rl.total_linhas_processadas}",
            f"  - Linhas válidas           : {rl.total_validos}",
            f"  - Linhas inválidas         : {rl.total_invalidos}",
            f"  - Taxa de aproveitamento   : {rl.taxa_aproveitamento:.2f}%",
        ]
        if not rl.erros:
            secao.append("  - Erros registrados        : Nenhum")
            return secao

        secao.append("  - Detalhamento dos erros   :")
        for erro in rl.erros:
            bruto = ", ".join(erro.dados_brutos) if erro.dados_brutos else "<vazio>"
            secao.append(
                f"      * Linha {erro.numero_linha}: {erro.motivo} | Dados: [{bruto}]"
            )
        return secao


# ==============================================================================
# Fachada Principal do Analisador
# ==============================================================================


class AnalisadorVendas:
    """Orquestra leitura, filtragem, agregação e geração de relatórios CSV."""

    def __init__(
        self,
        delimitador: str = ",",
        leitor: Optional[LeitorVendasCSV] = None,
        filtro: Optional[FiltroVendas] = None,
        agregador: Optional[AgregadorMetricas] = None,
    ) -> None:
        self._leitor = leitor or LeitorVendasCSV(delimitador=delimitador)
        self._filtro = filtro or FiltroVendas()
        self._agregador = agregador or AgregadorMetricas()
        self._ultimo_resultado: Optional[ResultadoLeitura] = None

    @property
    def resultado_leitura(self) -> ResultadoLeitura:
        """Retorna o último ResultadoLeitura carregado."""
        if self._ultimo_resultado is None:
            raise DadosNaoCarregadosError(
                "Nenhum dado CSV foi carregado. Utilize 'carregar_arquivo' ou 'carregar_texto'."
            )
        return self._ultimo_resultado

    @property
    def registros_validos(self) -> tuple[RegistroVenda, ...]:
        """Retorna os registros válidos da carga atual."""
        return self.resultado_leitura.registros

    @property
    def erros_leitura(self) -> tuple[ErroLeitura, ...]:
        """Retorna os erros registrados durante a carga atual."""
        return self.resultado_leitura.erros

    def carregar_arquivo(
        self,
        caminho: Union[str, Path],
        encoding: str = "utf-8-sig",
    ) -> ResultadoLeitura:
        """Carrega dados de um arquivo CSV em disco."""
        self._ultimo_resultado = self._leitor.carregar_arquivo(caminho, encoding=encoding)
        return self._ultimo_resultado

    def carregar_texto(self, conteudo_csv: str) -> ResultadoLeitura:
        """Carrega dados de uma string CSV em memória."""
        self._ultimo_resultado = self._leitor.carregar_texto(conteudo_csv)
        return self._ultimo_resultado

    def filtrar(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[str] = None,
        regiao: Optional[str] = None,
        status: Optional[Union[StatusVenda, str]] = None,
    ) -> tuple[RegistroVenda, ...]:
        """Filtra os registros válidos conforme critérios opcionais."""
        criterios = self._filtro.normalizar_criterios(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        return self._filtro.aplicar(self.registros_validos, criterios)

    def gerar_relatorio(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[str] = None,
        regiao: Optional[str] = None,
        status: Optional[Union[StatusVenda, str]] = None,
        top_n: int = 5,
    ) -> RelatorioVendas:
        """Gera o relatório consolidado aplicando os filtros solicitados."""
        resultado = self.resultado_leitura
        criterios = self._filtro.normalizar_criterios(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        filtrados = self._filtro.aplicar(resultado.registros, criterios)

        metricas_gerais = self._agregador.calcular_metricas_gerais(filtrados)
        por_categoria = self._agregador.agregar_por_categoria(filtrados)
        por_regiao = self._agregador.agregar_por_regiao(filtrados)
        ranking_receita = self._agregador.ranquear_produtos(
            filtrados, top_n=top_n, criterio=CriterioRanking.RECEITA
        )
        ranking_quantidade = self._agregador.ranquear_produtos(
            filtrados, top_n=top_n, criterio=CriterioRanking.QUANTIDADE
        )

        datas_filtradas = [r.data_hora for r in filtrados]
        efetivo_inicio = min(datas_filtradas) if datas_filtradas else None
        efetivo_fim = max(datas_filtradas) if datas_filtradas else None

        return RelatorioVendas(
            criterios_filtro=criterios,
            periodo_efetivo_inicio=efetivo_inicio,
            periodo_efetivo_fim=efetivo_fim,
            metricas_gerais=metricas_gerais,
            por_categoria=por_categoria,
            por_regiao=por_regiao,
            top_n=top_n,
            ranking_produtos_receita=ranking_receita,
            ranking_produtos_quantidade=ranking_quantidade,
            resultado_leitura=resultado,
        )


# ==============================================================================
# Demonstração de Uso
# ==============================================================================

if __name__ == "__main__":
    csv_exemplo = """id_transacao,data_hora,produto,categoria,quantidade,preco_unitario,regiao,status
TX001,2026-01-10 09:15:00,Notebook Pro,Eletrônicos,2,4500.00,Sudeste,concluida
TX002,2026-01-12 14:30:00,Mouse Sem Fio,Periféricos,5,120.50,Sul,concluída
TX003,15/01/2026 11:00:00,Teclado Mecânico,Periféricos,3,350.00,Sudeste,concluida
TX004,2026-01-18 16:45:00,Monitor 27",Eletrônicos,1,1899.90,Nordeste,pendente
TX005,data_invalida,Cadeira Gamer,Móveis,1,1200.00,Sul,concluida
TX006,2026-01-20 10:00:00,,Eletrônicos,1,500.00,Norte,concluida
TX007,2026-01-21 12:00:00,Webcam HD,Periféricos,0,250.00,Sudeste,concluida
TX008,2026-01-22 15:00:00,Headset USB,Periféricos,2,-99.90,Centro-Oeste,concluida
TX009,2026-01-23 18:00:00,SSD 1TB,Armazenamento,4,420.00,Sul,desconhecido
TX010,2026-01-24 08:20:00,SSD 1TB,Armazenamento,4,420.00,Sudeste
TX011,2026-01-25 19:10:00,SSD 1TB,Armazenamento,4,420.00,Sul,concluida,campo_extra
TX012,2026-01-26 20:00:00,Cabo HDMI,Acessórios,10,45.00,Nordeste,cancelada
"""

    analisador = AnalisadorVendas()
    analisador.carregar_texto(csv_exemplo)

    relatorio = analisador.gerar_relatorio(
        data_inicio=date(2026, 1, 1),
        data_fim=date(2026, 1, 31),
        status="concluida",
        top_n=3,
    )

    print(relatorio.para_texto())
    print("\nJSON ESTRUTURADO:")
    print(relatorio.para_json())
