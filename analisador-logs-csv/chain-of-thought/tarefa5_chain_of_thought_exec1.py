from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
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
    """Exceção base para erros do analisador de logs e vendas CSV."""


class FonteDadosError(AnalisadorVendasError):
    """Erro ao acessar, decodificar ou iniciar a leitura da fonte CSV."""


class CabecalhoCSVInvalidoError(AnalisadorVendasError):
    """Erro quando o cabeçalho CSV não possui as colunas esperadas ou é inválido."""


class FiltroInvalidoError(AnalisadorVendasError):
    """Erro decorrente de parâmetros de filtragem inválidos."""


class ParametroRelatorioInvalidoError(AnalisadorVendasError):
    """Erro decorrente de parâmetros inválidos para geração de relatório."""


# ==============================================================================
# Utilitários Internos
# ==============================================================================


def _remover_acentos(texto: str) -> str:
    """Remove marcas diacríticas mantendo os caracteres base."""
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(ch for ch in normalizado if not unicodedata.combining(ch))


def _normalizar_token(texto: str) -> str:
    """Normaliza identificadores textuais (cabeçalhos e status)."""
    limpo = _remover_acentos(texto.strip()).lower()
    return re.sub(r"[\s\-]+", "_", limpo)


def _arredondar_monetario(valor: Decimal) -> Decimal:
    """Arredonda um valor Decimal para duas casas decimais."""
    return valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _para_float_monetario(valor: Decimal) -> float:
    """Converte Decimal monetário para float serializável com duas casas."""
    return float(_arredondar_monetario(valor))


def _formatar_moeda(valor: Decimal) -> str:
    """Formata valor Decimal no padrão monetário brasileiro."""
    quantizado = _arredondar_monetario(valor)
    return f"R$ {quantizado:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ==============================================================================
# Enumerações
# ==============================================================================


class StatusVenda(str, Enum):
    """Status válidos para uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    REEMBOLSADA = "reembolsada"

    @classmethod
    def from_string(cls, valor: str) -> StatusVenda:
        """Converte texto livre (com tolerância a sinônimos e acentos) em StatusVenda."""
        token = _normalizar_token(valor)
        if not token:
            raise ValueError("Status vazio.")
        status = _MAPA_SINONIMOS_STATUS.get(token)
        if status is None:
            raise ValueError(f"Status desconhecido: '{valor}'.")
        return status


_MAPA_SINONIMOS_STATUS: dict[str, StatusVenda] = {
    # Concluída
    "concluida": StatusVenda.CONCLUIDA,
    "concluido": StatusVenda.CONCLUIDA,
    "completed": StatusVenda.CONCLUIDA,
    "finalizada": StatusVenda.CONCLUIDA,
    "finalizado": StatusVenda.CONCLUIDA,
    "aprovada": StatusVenda.CONCLUIDA,
    "aprovado": StatusVenda.CONCLUIDA,
    "paga": StatusVenda.CONCLUIDA,
    "pago": StatusVenda.CONCLUIDA,
    "paid": StatusVenda.CONCLUIDA,
    # Pendente
    "pendente": StatusVenda.PENDENTE,
    "pending": StatusVenda.PENDENTE,
    "aguardando": StatusVenda.PENDENTE,
    "processando": StatusVenda.PENDENTE,
    "em_processamento": StatusVenda.PENDENTE,
    # Cancelada
    "cancelada": StatusVenda.CANCELADA,
    "cancelado": StatusVenda.CANCELADA,
    "cancelled": StatusVenda.CANCELADA,
    "canceled": StatusVenda.CANCELADA,
    # Reembolsada
    "reembolsada": StatusVenda.REEMBOLSADA,
    "reembolsado": StatusVenda.REEMBOLSADA,
    "refunded": StatusVenda.REEMBOLSADA,
    "estornada": StatusVenda.REEMBOLSADA,
    "estornado": StatusVenda.REEMBOLSADA,
}


class CriterioRanking(str, Enum):
    """Critério de ordenação para o ranking dos produtos mais vendidos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"
    AMBOS = "ambos"

    @classmethod
    def from_valor(cls, valor: Union[CriterioRanking, str]) -> CriterioRanking:
        """Valida e converte um critério de ranking informado como Enum ou texto."""
        if isinstance(valor, cls):
            return valor
        if isinstance(valor, str):
            token = _normalizar_token(valor)
            try:
                return cls(token)
            except ValueError as exc:
                raise ParametroRelatorioInvalidoError(
                    f"Critério de ranking inválido: '{valor}'. "
                    f"Opções válidas: {[c.value for c in cls]}."
                ) from exc
        raise ParametroRelatorioInvalidoError(
            f"Critério de ranking deve ser CriterioRanking ou str, recebido: {type(valor).__name__}."
        )


# ==============================================================================
# Entidades de Domínio e Estruturas de Dados
# ==============================================================================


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
    status: StatusVenda

    @property
    def valor_total(self) -> Decimal:
        """Calcula a receita bruta do registro (quantidade * preço unitário)."""
        return Decimal(self.quantidade) * self.preco_unitario

    def to_dict(self) -> dict[str, Any]:
        """Converte o registro para dicionário serializável em JSON."""
        return {
            "id_transacao": self.id_transacao,
            "data_hora": self.data_hora.isoformat(),
            "produto": self.produto,
            "categoria": self.categoria,
            "quantidade": self.quantidade,
            "preco_unitario": float(self.preco_unitario),
            "valor_total": _para_float_monetario(self.valor_total),
            "regiao": self.regiao,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class ErroRegistro:
    """Registra detalhes de uma linha rejeitada durante a leitura do CSV."""

    numero_linha: int
    dados_brutos: str
    motivo: str

    def to_dict(self) -> dict[str, Any]:
        """Converte o erro de registro para dicionário."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class QualidadeDados:
    """Consolida métricas de qualidade e falhas ocorridas na ingestão do CSV."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: tuple[ErroRegistro, ...]

    @property
    def taxa_aproveitamento_percentual(self) -> float:
        """Retorna o percentual de linhas válidas sobre o total processado."""
        if self.linhas_processadas == 0:
            return 0.0
        return round((self.linhas_validas / self.linhas_processadas) * 100.0, 2)

    def to_dict(self) -> dict[str, Any]:
        """Converte o sumário de qualidade de dados para dicionário."""
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "taxa_aproveitamento_percentual": self.taxa_aproveitamento_percentual,
            "erros": [erro.to_dict() for erro in self.erros],
        }


@dataclass(frozen=True)
class ResultadoCarga:
    """Resultado completo do carregamento de uma fonte CSV."""

    registros: tuple[RegistroVenda, ...]
    qualidade: QualidadeDados


@dataclass(frozen=True)
class CriterioFiltro:
    """Especifica os critérios opcionais de filtragem sobre os registros."""

    data_inicio: Optional[Union[datetime, date, str]] = None
    data_fim: Optional[Union[datetime, date, str]] = None
    categoria: Optional[Union[str, Sequence[str]]] = None
    regiao: Optional[Union[str, Sequence[str]]] = None
    status: Optional[Union[StatusVenda, str, Sequence[Union[StatusVenda, str]]]] = None


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas consolidadas calculadas sobre os registros filtrados."""

    receita_total: Decimal
    quantidade_total_itens: int
    numero_transacoes_validas: int
    ticket_medio: Decimal

    def to_dict(self) -> dict[str, Any]:
        """Converte as métricas gerais para dicionário."""
        return {
            "receita_total": _para_float_monetario(self.receita_total),
            "quantidade_total_itens": self.quantidade_total_itens,
            "numero_transacoes_validas": self.numero_transacoes_validas,
            "ticket_medio": _para_float_monetario(self.ticket_medio),
        }


@dataclass(frozen=True)
class AgregacaoDimensao:
    """Representa métricas agregadas para uma categoria ou região."""

    nome: str
    receita: Decimal
    quantidade: int
    transacoes: int

    def to_dict(self) -> dict[str, Any]:
        """Converte a agregação de dimensão para dicionário."""
        return {
            "nome": self.nome,
            "receita": _para_float_monetario(self.receita),
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Entrada no ranking dos produtos mais vendidos."""

    posicao: int
    produto: str
    receita: Decimal
    quantidade: int
    transacoes: int

    def to_dict(self) -> dict[str, Any]:
        """Converte o item de ranking para dicionário."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "receita": _para_float_monetario(self.receita),
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Descreve o intervalo de datas solicitado no filtro e observado nos dados."""

    filtro_inicio: Optional[datetime]
    filtro_fim: Optional[datetime]
    primeira_transacao: Optional[datetime]
    ultima_transacao: Optional[datetime]

    def to_dict(self) -> dict[str, Any]:
        """Converte o período analisado para dicionário."""
        return {
            "filtro_inicio": self.filtro_inicio.isoformat() if self.filtro_inicio else None,
            "filtro_fim": self.filtro_fim.isoformat() if self.filtro_fim else None,
            "primeira_transacao": (
                self.primeira_transacao.isoformat() if self.primeira_transacao else None
            ),
            "ultima_transacao": (
                self.ultima_transacao.isoformat() if self.ultima_transacao else None
            ),
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado completo da análise de vendas."""

    periodo: PeriodoAnalisado
    filtros_aplicados: dict[str, Any]
    metricas_gerais: MetricasGerais
    por_categoria: tuple[AgregacaoDimensao, ...]
    por_regiao: tuple[AgregacaoDimensao, ...]
    criterio_ranking: CriterioRanking
    top_n: int
    ranking_por_receita: Optional[tuple[ItemRankingProduto, ...]]
    ranking_por_quantidade: Optional[tuple[ItemRankingProduto, ...]]
    qualidade_dados: QualidadeDados

    def to_dict(self) -> dict[str, Any]:
        """Retorna a representação estruturada do relatório em dicionário."""
        ranking_dict: dict[str, Any] = {
            "criterio": self.criterio_ranking.value,
            "top_n": self.top_n,
        }
        if self.ranking_por_receita is not None:
            ranking_dict["por_receita"] = [item.to_dict() for item in self.ranking_por_receita]
        if self.ranking_por_quantidade is not None:
            ranking_dict["por_quantidade"] = [
                item.to_dict() for item in self.ranking_por_quantidade
            ]

        return {
            "periodo_analisado": self.periodo.to_dict(),
            "filtros_aplicados": dict(self.filtros_aplicados),
            "metricas_gerais": self.metricas_gerais.to_dict(),
            "detalhamento_por_categoria": [item.to_dict() for item in self.por_categoria],
            "detalhamento_por_regiao": [item.to_dict() for item in self.por_regiao],
            "ranking_produtos": ranking_dict,
            "qualidade_dados": self.qualidade_dados.to_dict(),
        }

    def to_json(self, indent: int = 2) -> str:
        """Serializa o relatório em string JSON formatada."""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent)

    def to_text(self) -> str:
        """Gera a representação textual legível do relatório."""
        return FormatadorRelatorioTexto().formatar(self)

    def __str__(self) -> str:
        return self.to_text()


# ==============================================================================
# Validação e Parsing de Registros CSV
# ==============================================================================


class ValidadorRegistroVenda:
    """Valida cabeçalho e registros individuais de vendas vindos do CSV."""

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

    ALIASES_COLUNAS: dict[str, str] = {
        "id_transacao": "id_transacao",
        "id": "id_transacao",
        "transacao_id": "id_transacao",
        "id_venda": "id_transacao",
        "codigo_transacao": "id_transacao",
        "data_hora": "data_hora",
        "data": "data_hora",
        "datahora": "data_hora",
        "timestamp": "data_hora",
        "data_venda": "data_hora",
        "produto": "produto",
        "nome_produto": "produto",
        "item": "produto",
        "categoria": "categoria",
        "categoria_produto": "categoria",
        "quantidade": "quantidade",
        "qtd": "quantidade",
        "qtde": "quantidade",
        "preco_unitario": "preco_unitario",
        "preco": "preco_unitario",
        "valor_unitario": "preco_unitario",
        "regiao": "regiao",
        "regiao_venda": "regiao",
        "localidade": "regiao",
        "status": "status",
        "status_venda": "status",
        "situacao": "status",
    }

    FORMATOS_DATA_HORA: tuple[str, ...] = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
    )

    _PADRAO_INTEIRO = re.compile(r"^[+-]?\d+$")

    def mapear_cabecalho(self, cabecalho: Sequence[str]) -> dict[str, int]:
        """Valida o cabeçalho CSV e mapeia cada campo obrigatório ao seu índice."""
        if not cabecalho or all(not col.strip() for col in cabecalho):
            raise CabecalhoCSVInvalidoError("Cabeçalho CSV vazio.")

        mapa: dict[str, int] = {}
        for indice, nome_coluna in enumerate(cabecalho):
            token = _normalizar_token(nome_coluna)
            campo_canonico = self.ALIASES_COLUNAS.get(token)
            if campo_canonico is None:
                continue
            if campo_canonico in mapa:
                raise CabecalhoCSVInvalidoError(
                    f"Coluna duplicada para o campo '{campo_canonico}' no cabeçalho."
                )
            mapa[campo_canonico] = indice

        faltantes = [c for c in self.CAMPOS_OBRIGATORIOS if c not in mapa]
        if faltantes:
            raise CabecalhoCSVInvalidoError(
                f"Colunas obrigatórias ausentes no cabeçalho CSV: {', '.join(faltantes)}."
            )
        return mapa

    @classmethod
    def parse_data_hora(cls, valor: str) -> tuple[datetime, bool]:
        """Faz parsing de data/hora e indica se o texto inclui componente de horário."""
        texto = valor.strip()
        if not texto:
            raise ValueError("Data/hora vazia.")

        for formato in cls.FORMATOS_DATA_HORA:
            try:
                dt = datetime.strptime(texto, formato)
                return dt, ("%H" in formato)
            except ValueError:
                continue

        if "-" in texto:
            iso_texto = texto[:-1] + "+00:00" if texto.endswith(("Z", "z")) else texto
            try:
                dt = datetime.fromisoformat(iso_texto)
                if dt.tzinfo is not None:
                    dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
                possui_hora = ("T" in texto) or (" " in texto) or (":" in texto)
                return dt, possui_hora
            except ValueError:
                pass

        raise ValueError(f"Data/hora em formato inválido ('{valor}').")

    @classmethod
    def parse_quantidade(cls, valor: str) -> int:
        """Valida e converte quantidade inteira estritamente positiva."""
        texto = valor.strip()
        if not cls._PADRAO_INTEIRO.match(texto):
            raise ValueError(f"Quantidade não é um inteiro válido ('{valor}').")
        quantidade = int(texto)
        if quantidade <= 0:
            raise ValueError(f"Quantidade deve ser maior que zero (recebido: {quantidade}).")
        return quantidade

    @staticmethod
    def parse_preco_unitario(valor: str) -> Decimal:
        """Valida e converte preço unitário decimal finito e estritamente positivo."""
        texto = valor.strip()
        if not texto or "_" in texto:
            raise ValueError(f"Preço unitário não é um número válido ('{valor}').")
        try:
            preco = Decimal(texto)
        except InvalidOperation as exc:
            raise ValueError(f"Preço unitário não conversível ('{valor}').") from exc
        if not preco.is_finite():
            raise ValueError(f"Preço unitário deve ser um número finito ('{valor}').")
        if preco <= Decimal("0"):
            raise ValueError(f"Preço unitário deve ser maior que zero (recebido: {preco}).")
        return preco

    def validar_linha(
        self,
        numero_linha: int,
        linha: Sequence[str],
        dados_brutos: str,
        mapa_colunas: dict[str, int],
        total_colunas_cabecalho: int,
    ) -> tuple[Optional[RegistroVenda], Optional[ErroRegistro]]:
        """Valida uma linha do CSV, retornando RegistroVenda ou ErroRegistro."""
        qtd_colunas = len(linha)
        if qtd_colunas != total_colunas_cabecalho:
            if qtd_colunas == 0:
                motivo = (
                    f"Linha vazia: esperadas {total_colunas_cabecalho} colunas, encontradas 0."
                )
            elif qtd_colunas < total_colunas_cabecalho:
                motivo = (
                    f"Colunas faltantes: esperadas {total_colunas_cabecalho}, "
                    f"encontradas {qtd_colunas}."
                )
            else:
                motivo = (
                    f"Colunas extras: esperadas {total_colunas_cabecalho}, "
                    f"encontradas {qtd_colunas}."
                )
            return None, ErroRegistro(numero_linha, dados_brutos, motivo)

        valores = {
            campo: linha[indice].strip() for campo, indice in mapa_colunas.items()
        }
        erros_linha: list[str] = []

        for campo in self.CAMPOS_OBRIGATORIOS:
            if not valores[campo]:
                erros_linha.append(f"Campo obrigatório '{campo}' vazio")

        data_hora: Optional[datetime] = None
        if valores["data_hora"]:
            try:
                data_hora, _ = self.parse_data_hora(valores["data_hora"])
            except ValueError as exc:
                erros_linha.append(str(exc))

        quantidade: Optional[int] = None
        if valores["quantidade"]:
            try:
                quantidade = self.parse_quantidade(valores["quantidade"])
            except ValueError as exc:
                erros_linha.append(str(exc))

        preco_unitario: Optional[Decimal] = None
        if valores["preco_unitario"]:
            try:
                preco_unitario = self.parse_preco_unitario(valores["preco_unitario"])
            except ValueError as exc:
                erros_linha.append(str(exc))

        status: Optional[StatusVenda] = None
        if valores["status"]:
            try:
                status = StatusVenda.from_string(valores["status"])
            except ValueError as exc:
                erros_linha.append(str(exc))

        if erros_linha:
            return None, ErroRegistro(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo="; ".join(erros_linha),
            )

        assert data_hora is not None
        assert quantidade is not None
        assert preco_unitario is not None
        assert status is not None

        registro = RegistroVenda(
            id_transacao=valores["id_transacao"],
            data_hora=data_hora,
            produto=valores["produto"],
            categoria=valores["categoria"],
            quantidade=quantidade,
            preco_unitario=preco_unitario,
            regiao=valores["regiao"],
            status=status,
        )
        return registro, None


# ==============================================================================
# Leitor de CSV com Rastreamento de Linhas Brutas
# ==============================================================================


class _RastreadorLinhas:
    """Iterador auxiliar que captura o número e o texto bruto das linhas lidas."""

    def __init__(self, stream: Iterable[str]) -> None:
        self._iter = iter(stream)
        self._buffer: list[str] = []
        self.linha_atual: int = 0

    def __iter__(self) -> _RastreadorLinhas:
        return self

    def __next__(self) -> str:
        linha = next(self._iter)
        self.linha_atual += 1
        self._buffer.append(linha.rstrip("\r\n"))
        return linha

    def consumir_registro_bruto(self) -> tuple[int, str]:
        """Retorna a linha inicial e o conteúdo bruto acumulado para o último registro."""
        if not self._buffer:
            return self.linha_atual, ""
        numero_inicial = self.linha_atual - len(self._buffer) + 1
        bruto = "\n".join(self._buffer)
        self._buffer.clear()
        return numero_inicial, bruto


class LeitorCSVVendas:
    """Responsável por carregar registros de vendas de arquivo ou texto CSV."""

    def __init__(
        self,
        delimitador: str = ",",
        codificacao: str = "utf-8-sig",
        validador: Optional[ValidadorRegistroVenda] = None,
    ) -> None:
        if len(delimitador) != 1:
            raise FonteDadosError("O delimitador CSV deve conter exatamente 1 caractere.")
        self._delimitador = delimitador
        self._codificacao = codificacao
        self._validador = validador or ValidadorRegistroVenda()

    def carregar_arquivo(self, caminho: Union[str, Path]) -> ResultadoCarga:
        """Lê e valida registros de vendas a partir de um arquivo CSV em disco."""
        path = Path(caminho)
        try:
            with path.open("r", encoding=self._codificacao, newline="") as arquivo:
                return self.carregar_stream(arquivo)
        except FileNotFoundError as exc:
            raise FonteDadosError(f"Arquivo CSV não encontrado: '{path}'.") from exc
        except IsADirectoryError as exc:
            raise FonteDadosError(f"O caminho informado é um diretório: '{path}'.") from exc
        except PermissionError as exc:
            raise FonteDadosError(f"Sem permissão para ler o arquivo: '{path}'.") from exc
        except UnicodeDecodeError as exc:
            raise FonteDadosError(
                f"Erro de decodificação ({self._codificacao}) ao ler '{path}': {exc}"
            ) from exc
        except OSError as exc:
            raise FonteDadosError(f"Erro de E/S ao ler o arquivo '{path}': {exc}") from exc

    def carregar_texto(self, conteudo: str) -> ResultadoCarga:
        """Lê e valida registros de vendas a partir de conteúdo CSV em memória."""
        if not isinstance(conteudo, str):
            raise FonteDadosError("O conteúdo CSV em memória deve ser uma string.")
        conteudo_limpo = conteudo.lstrip("\ufeff")
        stream = io.StringIO(conteudo_limpo, newline="")
        return self.carregar_stream(stream)

    def carregar_stream(self, stream: TextIO) -> ResultadoCarga:
        """Lê e valida registros de vendas a partir de um stream textual."""
        rastreador = _RastreadorLinhas(stream)
        leitor = csv.reader(rastreador, delimiter=self._delimitador)

        try:
            cabecalho = next(leitor)
        except StopIteration as exc:
            raise FonteDadosError(
                "Fonte CSV vazia: nenhum cabeçalho encontrado."
            ) from exc
        except csv.Error as exc:
            raise CabecalhoCSVInvalidoError(
                f"Erro de sintaxe CSV ao ler o cabeçalho: {exc}"
            ) from exc

        rastreador.consumir_registro_bruto()
        mapa_colunas = self._validador.mapear_cabecalho(cabecalho)
        total_colunas_cabecalho = len(cabecalho)

        registros: list[RegistroVenda] = []
        erros: list[ErroRegistro] = []
        linhas_processadas = 0

        while True:
            linha_antes = rastreador.linha_atual
            try:
                linha = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                num_linha, dados_brutos = rastreador.consumir_registro_bruto()
                linhas_processadas += 1
                erros.append(
                    ErroRegistro(
                        numero_linha=num_linha,
                        dados_brutos=dados_brutos,
                        motivo=f"Erro de sintaxe CSV: {exc}",
                    )
                )
                if rastreador.linha_atual == linha_antes:
                    break
                continue

            num_linha, dados_brutos = rastreador.consumir_registro_bruto()
            linhas_processadas += 1
            registro, erro = self._validador.validar_linha(
                numero_linha=num_linha,
                linha=linha,
                dados_brutos=dados_brutos,
                mapa_colunas=mapa_colunas,
                total_colunas_cabecalho=total_colunas_cabecalho,
            )
            if erro is not None:
                erros.append(erro)
            elif registro is not None:
                registros.append(registro)

        qualidade = QualidadeDados(
            linhas_processadas=linhas_processadas,
            linhas_validas=len(registros),
            linhas_invalidas=len(erros),
            erros=tuple(erros),
        )
        return ResultadoCarga(registros=tuple(registros), qualidade=qualidade)


# ==============================================================================
# Filtragem de Registros
# ==============================================================================


class FiltroVendas:
    """Valida critérios e filtra registros de venda por período e atributos."""

    @staticmethod
    def _normalizar_data_limite(
        valor: Optional[Union[datetime, date, str]],
        nome_campo: str,
        eh_fim: bool,
    ) -> Optional[datetime]:
        if valor is None:
            return None
        if isinstance(valor, datetime):
            if valor.tzinfo is not None:
                return valor.astimezone(timezone.utc).replace(tzinfo=None)
            return valor
        if isinstance(valor, date):
            return datetime.combine(valor, time.max if eh_fim else time.min)
        if isinstance(valor, str):
            try:
                dt, possui_hora = ValidadorRegistroVenda.parse_data_hora(valor)
            except ValueError as exc:
                raise FiltroInvalidoError(f"{nome_campo} inválido: {exc}") from exc
            if not possui_hora and eh_fim:
                return datetime.combine(dt.date(), time.max)
            return dt
        raise FiltroInvalidoError(
            f"{nome_campo} deve ser datetime, date ou str; recebido: {type(valor).__name__}."
        )

    @staticmethod
    def _normalizar_valores_texto(
        valor: Optional[Union[str, Sequence[str]]],
        nome_campo: str,
    ) -> Optional[frozenset[str]]:
        if valor is None:
            return None
        if isinstance(valor, str):
            itens: Iterable[Any] = [valor]
        elif isinstance(valor, Sequence) and not isinstance(valor, (bytes, bytearray)):
            itens = valor
            if len(valor) == 0:
                raise FiltroInvalidoError(
                    f"Filtro '{nome_campo}' não pode ser uma sequência vazia."
                )
        else:
            raise FiltroInvalidoError(
                f"Filtro '{nome_campo}' deve ser str ou sequência de str."
            )

        normalizados: set[str] = set()
        for item in itens:
            if not isinstance(item, str) or not item.strip():
                raise FiltroInvalidoError(
                    f"Filtro '{nome_campo}' contém valor inválido ou vazio."
                )
            normalizados.add(item.strip().casefold())
        return frozenset(normalizados)

    @staticmethod
    def _normalizar_status(
        valor: Optional[Union[StatusVenda, str, Sequence[Union[StatusVenda, str]]]],
    ) -> Optional[frozenset[StatusVenda]]:
        if valor is None:
            return None
        if isinstance(valor, (StatusVenda, str)):
            itens: Iterable[Any] = [valor]
        elif isinstance(valor, Sequence) and not isinstance(valor, (bytes, bytearray)):
            itens = valor
            if len(valor) == 0:
                raise FiltroInvalidoError("Filtro 'status' não pode ser uma sequência vazia.")
        else:
            raise FiltroInvalidoError(
                "Filtro 'status' deve ser StatusVenda, str ou sequência desses tipos."
            )

        normalizados: set[StatusVenda] = set()
        for item in itens:
            if isinstance(item, StatusVenda):
                normalizados.add(item)
            elif isinstance(item, str):
                try:
                    normalizados.add(StatusVenda.from_string(item))
                except ValueError as exc:
                    raise FiltroInvalidoError(f"Filtro 'status' inválido: {exc}") from exc
            else:
                raise FiltroInvalidoError(
                    f"Elemento inválido em filtro 'status': {type(item).__name__}."
                )
        return frozenset(normalizados)

    def preparar_criterio(
        self, criterio: CriterioFiltro
    ) -> tuple[
        Optional[datetime],
        Optional[datetime],
        Optional[frozenset[str]],
        Optional[frozenset[str]],
        Optional[frozenset[StatusVenda]],
        dict[str, Any],
    ]:
        """Normaliza e valida todos os parâmetros do critério de filtro."""
        dt_inicio = self._normalizar_data_limite(
            criterio.data_inicio, "data_inicio", eh_fim=False
        )
        dt_fim = self._normalizar_data_limite(criterio.data_fim, "data_fim", eh_fim=True)
        if dt_inicio is not None and dt_fim is not None and dt_inicio > dt_fim:
            raise FiltroInvalidoError(
                "data_inicio não pode ser posterior a data_fim."
            )

        categorias = self._normalizar_valores_texto(criterio.categoria, "categoria")
        regioes = self._normalizar_valores_texto(criterio.regiao, "regiao")
        statuses = self._normalizar_status(criterio.status)

        resumo_filtros = {
            "data_inicio": dt_inicio.isoformat() if dt_inicio else None,
            "data_fim": dt_fim.isoformat() if dt_fim else None,
            "categoria": sorted(categorias) if categorias else None,
            "regiao": sorted(regioes) if regioes else None,
            "status": sorted(s.value for s in statuses) if statuses else None,
        }
        return dt_inicio, dt_fim, categorias, regioes, statuses, resumo_filtros

    def aplicar(
        self,
        registros: Sequence[RegistroVenda],
        criterio: CriterioFiltro,
    ) -> tuple[RegistroVenda, ...]:
        """Filtra os registros válidos segundo os critérios especificados."""
        dt_inicio, dt_fim, categorias, regioes, statuses, _ = self.preparar_criterio(
            criterio
        )
        resultado: list[RegistroVenda] = []
        for reg in registros:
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
            resultado.append(reg)
        return tuple(resultado)


# ==============================================================================
# Agregação de Métricas e Rankings
# ==============================================================================


class AgregadorMetricasVendas:
    """Calcula métricas gerais, agregações dimensionais e rankings de produtos."""

    def calcular_metricas_gerais(
        self, registros: Sequence[RegistroVenda]
    ) -> MetricasGerais:
        """Calcula receita total, itens vendidos, total de transações e ticket médio."""
        total_transacoes = len(registros)
        if total_transacoes == 0:
            return MetricasGerais(
                receita_total=Decimal("0.00"),
                quantidade_total_itens=0,
                numero_transacoes_validas=0,
                ticket_medio=Decimal("0.00"),
            )

        receita_bruta = sum((r.valor_total for r in registros), Decimal("0.00"))
        quantidade_total = sum(r.quantidade for r in registros)
        ticket_medio = receita_bruta / Decimal(total_transacoes)

        return MetricasGerais(
            receita_total=_arredondar_monetario(receita_bruta),
            quantidade_total_itens=quantidade_total,
            numero_transacoes_validas=total_transacoes,
            ticket_medio=_arredondar_monetario(ticket_medio),
        )

    @staticmethod
    def _agrupar_por_chave(
        registros: Sequence[RegistroVenda],
        extrator_nome: Callable[[RegistroVenda], str],
    ) -> list[dict[str, Any]]:
        """Agrupa receita, quantidade e transações por chave textual case-insensitive."""
        grupos: dict[str, dict[str, Any]] = {}
        for reg in registros:
            nome_exibicao = extrator_nome(reg)
            chave = nome_exibicao.casefold()
            if chave not in grupos:
                grupos[chave] = {
                    "nome": nome_exibicao,
                    "receita": Decimal("0.00"),
                    "quantidade": 0,
                    "transacoes": 0,
                }
            grupo = grupos[chave]
            grupo["receita"] += reg.valor_total
            grupo["quantidade"] += reg.quantidade
            grupo["transacoes"] += 1
        return list(grupos.values())

    def agregar_por_dimensao(
        self,
        registros: Sequence[RegistroVenda],
        extrator_nome: Callable[[RegistroVenda], str],
    ) -> tuple[AgregacaoDimensao, ...]:
        """Agrega métricas por uma dimensão (categoria ou região) ordenadas por receita."""
        grupos = self._agrupar_por_chave(registros, extrator_nome)
        grupos.sort(
            key=lambda g: (-g["receita"], -g["quantidade"], g["nome"].casefold())
        )
        return tuple(
            AgregacaoDimensao(
                nome=g["nome"],
                receita=_arredondar_monetario(g["receita"]),
                quantidade=g["quantidade"],
                transacoes=g["transacoes"],
            )
            for g in grupos
        )

    def gerar_ranking_produtos(
        self,
        registros: Sequence[RegistroVenda],
        top_n: int = 5,
        criterio: Union[CriterioRanking, str] = CriterioRanking.RECEITA,
    ) -> tuple[ItemRankingProduto, ...]:
        """Gera o ranking top-N de produtos por receita ou por quantidade."""
        if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1:
            raise ParametroRelatorioInvalidoError(
                f"top_n deve ser um inteiro maior ou igual a 1 (recebido: {top_n})."
            )

        criterio_enum = CriterioRanking.from_valor(criterio)
        if criterio_enum == CriterioRanking.AMBOS:
            raise ParametroRelatorioInvalidoError(
                "Especifique RECEITA ou QUANTIDADE ao gerar uma lista única de ranking."
            )

        grupos = self._agrupar_por_chave(registros, lambda r: r.produto)
        if criterio_enum == CriterioRanking.RECEITA:
            grupos.sort(
                key=lambda g: (-g["receita"], -g["quantidade"], g["nome"].casefold())
            )
        else:
            grupos.sort(
                key=lambda g: (-g["quantidade"], -g["receita"], g["nome"].casefold())
            )

        return tuple(
            ItemRankingProduto(
                posicao=idx,
                produto=g["nome"],
                receita=_arredondar_monetario(g["receita"]),
                quantidade=g["quantidade"],
                transacoes=g["transacoes"],
            )
            for idx, g in enumerate(grupos[:top_n], start=1)
        )


# ==============================================================================
# Formatação Textual de Relatório
# ==============================================================================


class FormatadorRelatorioTexto:
    """Formata um RelatorioVendas em representação textual estruturada e legível."""

    @staticmethod
    def _formatar_tabela(
        cabecalhos: Sequence[str], linhas: Sequence[Sequence[str]]
    ) -> list[str]:
        if not linhas:
            return ["  (Nenhum dado disponível)"]

        larguras = [len(c) for c in cabecalhos]
        for linha in linhas:
            for i, celula in enumerate(linha):
                larguras[i] = max(larguras[i], len(celula))

        def _renderizar_linha(valores: Sequence[str]) -> str:
            partes = [val.ljust(larguras[i]) for i, val in enumerate(valores)]
            return "  " + " | ".join(partes)

        separador = "  " + "-+-".join("-" * largura for largura in larguras)
        saida = [_renderizar_linha(cabecalhos), separador]
        for linha in linhas:
            saida.append(_renderizar_linha(linha))
        return saida

    def formatar(self, relatorio: RelatorioVendas) -> str:
        """Renderiza o relatório completo em string multi-linha."""
        linhas: list[str] = []
        linha_divisoria = "=" * 72

        linhas.append(linha_divisoria)
        linhas.append("RELATÓRIO DE ANÁLISE DE LOGS / VENDAS (CSV)")
        linhas.append(linha_divisoria)

        # 1. Período e Filtros
        linhas.append("")
        linhas.append("[1] PERÍODO ANALISADO E FILTROS")
        periodo = relatorio.periodo
        filtro_ini = (
            periodo.filtro_inicio.strftime("%Y-%m-%d %H:%M:%S")
            if periodo.filtro_inicio
            else "Não definido"
        )
        filtro_fim = (
            periodo.filtro_fim.strftime("%Y-%m-%d %H:%M:%S")
            if periodo.filtro_fim
            else "Não definido"
        )
        primeira = (
            periodo.primeira_transacao.strftime("%Y-%m-%d %H:%M:%S")
            if periodo.primeira_transacao
            else "-"
        )
        ultima = (
            periodo.ultima_transacao.strftime("%Y-%m-%d %H:%M:%S")
            if periodo.ultima_transacao
            else "-"
        )
        linhas.append(f"  Filtro de Data   : {filtro_ini} até {filtro_fim}")
        linhas.append(f"  Intervalo Efetivo: {primeira} até {ultima}")
        filtros = relatorio.filtros_aplicados
        linhas.append(
            f"  Categoria(s)     : {', '.join(filtros['categoria']) if filtros.get('categoria') else 'Todas'}"
        )
        linhas.append(
            f"  Região(ões)      : {', '.join(filtros['regiao']) if filtros.get('regiao') else 'Todas'}"
        )
        linhas.append(
            f"  Status           : {', '.join(filtros['status']) if filtros.get('status') else 'Todos'}"
        )

        # 2. Métricas Gerais
        linhas.append("")
        linhas.append("[2] MÉTRICAS GERAIS")
        mg = relatorio.metricas_gerais
        linhas.append(f"  Receita Total             : {_formatar_moeda(mg.receita_total)}")
        linhas.append(f"  Quantidade Total de Itens : {mg.quantidade_total_itens}")
        linhas.append(f"  Transações Válidas        : {mg.numero_transacoes_validas}")
        linhas.append(f"  Ticket Médio              : {_formatar_moeda(mg.ticket_medio)}")

        # 3. Detalhamento por Categoria
        linhas.append("")
        linhas.append("[3] DETALHAMENTO POR CATEGORIA")
        linhas.extend(
            self._formatar_tabela(
                ("Categoria", "Receita", "Itens", "Transações"),
                [
                    (
                        item.nome,
                        _formatar_moeda(item.receita),
                        str(item.quantidade),
                        str(item.transacoes),
                    )
                    for item in relatorio.por_categoria
                ],
            )
        )

        # 4. Detalhamento por Região
        linhas.append("")
        linhas.append("[4] DETALHAMENTO POR REGIÃO")
        linhas.extend(
            self._formatar_tabela(
                ("Região", "Receita", "Itens", "Transações"),
                [
                    (
                        item.nome,
                        _formatar_moeda(item.receita),
                        str(item.quantidade),
                        str(item.transacoes),
                    )
                    for item in relatorio.por_regiao
                ],
            )
        )

        # 5. Ranking de Produtos
        if relatorio.ranking_por_receita is not None:
            linhas.append("")
            linhas.append(f"[5A] RANKING DE PRODUTOS - TOP {relatorio.top_n} POR RECEITA")
            linhas.extend(
                self._formatar_tabela(
                    ("Pos", "Produto", "Receita", "Itens", "Transações"),
                    [
                        (
                            f"#{item.posicao}",
                            item.produto,
                            _formatar_moeda(item.receita),
                            str(item.quantidade),
                            str(item.transacoes),
                        )
                        for item in relatorio.ranking_por_receita
                    ],
                )
            )

        if relatorio.ranking_por_quantidade is not None:
            linhas.append("")
            linhas.append(
                f"[5B] RANKING DE PRODUTOS - TOP {relatorio.top_n} POR QUANTIDADE"
            )
            linhas.extend(
                self._formatar_tabela(
                    ("Pos", "Produto", "Itens", "Receita", "Transações"),
                    [
                        (
                            f"#{item.posicao}",
                            item.produto,
                            str(item.quantidade),
                            _formatar_moeda(item.receita),
                            str(item.transacoes),
                        )
                        for item in relatorio.ranking_por_quantidade
                    ],
                )
            )

        # 6. Qualidade dos Dados
        linhas.append("")
        linhas.append("[6] QUALIDADE DOS DADOS (INGESTÃO CSV)")
        qd = relatorio.qualidade_dados
        linhas.append(f"  Linhas Processadas   : {qd.linhas_processadas}")
        linhas.append(f"  Linhas Válidas       : {qd.linhas_validas}")
        linhas.append(f"  Linhas Inválidas     : {qd.linhas_invalidas}")
        linhas.append(f"  Taxa de Aproveitamento: {qd.taxa_aproveitamento_percentual:.2f}%")
        if qd.erros:
            linhas.append("  Detalhamento dos Erros:")
            for erro in qd.erros:
                linhas.append(
                    f"    - Linha {erro.numero_linha}: {erro.motivo} | Bruto: {erro.dados_brutos!r}"
                )
        else:
            linhas.append("  Detalhamento dos Erros: Nenhum erro encontrado.")

        linhas.append(linha_divisoria)
        return "\n".join(linhas)


# ==============================================================================
# Fachada Principal: AnalisadorVendas
# ==============================================================================


class AnalisadorVendas:
    """Fachada orientada a objetos para ingestão, filtragem e análise de vendas CSV."""

    def __init__(
        self,
        delimitador: str = ",",
        codificacao: str = "utf-8-sig",
        leitor: Optional[LeitorCSVVendas] = None,
        filtro: Optional[FiltroVendas] = None,
        agregador: Optional[AgregadorMetricasVendas] = None,
    ) -> None:
        self._leitor = leitor or LeitorCSVVendas(
            delimitador=delimitador, codificacao=codificacao
        )
        self._filtro = filtro or FiltroVendas()
        self._agregador = agregador or AgregadorMetricasVendas()
        self._resultado_carga: Optional[ResultadoCarga] = None

    @property
    def registros(self) -> tuple[RegistroVenda, ...]:
        """Retorna os registros válidos carregados até o momento."""
        if self._resultado_carga is None:
            return ()
        return self._resultado_carga.registros

    @property
    def qualidade_dados(self) -> QualidadeDados:
        """Retorna o sumário de qualidade dos dados da carga atual."""
        if self._resultado_carga is None:
            return QualidadeDados(
                linhas_processadas=0,
                linhas_validas=0,
                linhas_invalidas=0,
                erros=(),
            )
        return self._resultado_carga.qualidade

    def _atualizar_carga(
        self, nova_carga: ResultadoCarga, acumular: bool
    ) -> ResultadoCarga:
        if not acumular or self._resultado_carga is None:
            self._resultado_carga = nova_carga
            return nova_carga

        anterior = self._resultado_carga
        registros_combinados = anterior.registros + nova_carga.registros
        qualidade_combinada = QualidadeDados(
            linhas_processadas=(
                anterior.qualidade.linhas_processadas
                + nova_carga.qualidade.linhas_processadas
            ),
            linhas_validas=(
                anterior.qualidade.linhas_validas + nova_carga.qualidade.linhas_validas
            ),
            linhas_invalidas=(
                anterior.qualidade.linhas_invalidas
                + nova_carga.qualidade.linhas_invalidas
            ),
            erros=anterior.qualidade.erros + nova_carga.qualidade.erros,
        )
        self._resultado_carga = ResultadoCarga(
            registros=registros_combinados,
            qualidade=qualidade_combinada,
        )
        return self._resultado_carga

    def carregar_arquivo(
        self, caminho: Union[str, Path], acumular: bool = False
    ) -> ResultadoCarga:
        """Carrega registros de vendas a partir de um arquivo CSV em disco."""
        carga = self._leitor.carregar_arquivo(caminho)
        return self._atualizar_carga(carga, acumular=acumular)

    def carregar_texto(
        self, conteudo: str, acumular: bool = False
    ) -> ResultadoCarga:
        """Carrega registros de vendas a partir de texto CSV em memória."""
        carga = self._leitor.carregar_texto(conteudo)
        return self._atualizar_carga(carga, acumular=acumular)

    def _garantir_carga_realizada(self) -> ResultadoCarga:
        if self._resultado_carga is None:
            raise FonteDadosError(
                "Nenhum dado CSV foi carregado. Chame 'carregar_arquivo' ou "
                "'carregar_texto' antes de filtrar ou gerar relatórios."
            )
        return self._resultado_carga

    def filtrar(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[Union[str, Sequence[str]]] = None,
        regiao: Optional[Union[str, Sequence[str]]] = None,
        status: Optional[Union[StatusVenda, str, Sequence[Union[StatusVenda, str]]]] = None,
    ) -> tuple[RegistroVenda, ...]:
        """Filtra os registros carregados conforme período e critérios informados."""
        carga = self._garantir_carga_realizada()
        criterio = CriterioFiltro(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        return self._filtro.aplicar(carga.registros, criterio)

    def gerar_relatorio(
        self,
        data_inicio: Optional[Union[datetime, date, str]] = None,
        data_fim: Optional[Union[datetime, date, str]] = None,
        categoria: Optional[Union[str, Sequence[str]]] = None,
        regiao: Optional[Union[str, Sequence[str]]] = None,
        status: Optional[Union[StatusVenda, str, Sequence[Union[StatusVenda, str]]]] = None,
        top_n: int = 5,
        criterio_ranking: Union[CriterioRanking, str] = CriterioRanking.AMBOS,
    ) -> RelatorioVendas:
        """Aplica filtros aos dados carregados e gera o relatório completo de vendas."""
        carga = self._garantir_carga_realizada()
        criterio = CriterioFiltro(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        dt_inicio, dt_fim, _, _, _, resumo_filtros = self._filtro.preparar_criterio(
            criterio
        )
        filtrados = self._filtro.aplicar(carga.registros, criterio)

        return self.gerar_relatorio_de_registros(
            registros=filtrados,
            qualidade_dados=carga.qualidade,
            filtro_inicio=dt_inicio,
            filtro_fim=dt_fim,
            filtros_aplicados=resumo_filtros,
            top_n=top_n,
            criterio_ranking=criterio_ranking,
        )

    def gerar_relatorio_de_registros(
        self,
        registros: Sequence[RegistroVenda],
        qualidade_dados: Optional[QualidadeDados] = None,
        filtro_inicio: Optional[datetime] = None,
        filtro_fim: Optional[datetime] = None,
        filtros_aplicados: Optional[dict[str, Any]] = None,
        top_n: int = 5,
        criterio_ranking: Union[CriterioRanking, str] = CriterioRanking.AMBOS,
    ) -> RelatorioVendas:
        """Constrói um RelatorioVendas diretamente a partir de uma coleção de registros."""
        if not isinstance(top_n, int) or isinstance(top_n, bool) or top_n < 1:
            raise ParametroRelatorioInvalidoError(
                f"top_n deve ser um inteiro maior ou igual a 1 (recebido: {top_n})."
            )
        criterio_enum = CriterioRanking.from_valor(criterio_ranking)

        qualidade = qualidade_dados or self.qualidade_dados
        metricas_gerais = self._agregador.calcular_metricas_gerais(registros)
        por_categoria = self._agregador.agregar_por_dimensao(
            registros, lambda r: r.categoria
        )
        por_regiao = self._agregador.agregar_por_dimensao(registros, lambda r: r.regiao)

        ranking_receita: Optional[tuple[ItemRankingProduto, ...]] = None
        ranking_quantidade: Optional[tuple[ItemRankingProduto, ...]] = None

        if criterio_enum in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            ranking_receita = self._agregador.gerar_ranking_produtos(
                registros, top_n=top_n, criterio=CriterioRanking.RECEITA
            )
        if criterio_enum in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            ranking_quantidade = self._agregador.gerar_ranking_produtos(
                registros, top_n=top_n, criterio=CriterioRanking.QUANTIDADE
            )

        primeira = min((r.data_hora for r in registros), default=None)
        ultima = max((r.data_hora for r in registros), default=None)
        periodo = PeriodoAnalisado(
            filtro_inicio=filtro_inicio,
            filtro_fim=filtro_fim,
            primeira_transacao=primeira,
            ultima_transacao=ultima,
        )

        resumo_filtros = filtros_aplicados or {
            "data_inicio": filtro_inicio.isoformat() if filtro_inicio else None,
            "data_fim": filtro_fim.isoformat() if filtro_fim else None,
            "categoria": None,
            "regiao": None,
            "status": None,
        }

        return RelatorioVendas(
            periodo=periodo,
            filtros_aplicados=resumo_filtros,
            metricas_gerais=metricas_gerais,
            por_categoria=por_categoria,
            por_regiao=por_regiao,
            criterio_ranking=criterio_enum,
            top_n=top_n,
            ranking_por_receita=ranking_receita,
            ranking_por_quantidade=ranking_quantidade,
            qualidade_dados=qualidade,
        )


# ==============================================================================
# Demonstração de Uso
# ==============================================================================


if __name__ == "__main__":
    CSV_EXEMPLO = """id_transacao,data_hora,produto,categoria,quantidade,preco_unitario,regiao,status
T001,2026-01-10 09:15:00,Notebook Pro,Eletrônicos,2,4500.00,Sudeste,CONCLUIDA
T002,2026-01-12 14:30:00,Mouse Gamer,Periféricos,5,150.00,Sul,CONCLUIDA
T003,2026-01-15 11:00:00,Teclado Mecânico,Periféricos,3,320.00,Sudeste,concluída
T004,2026-01-20 16:45:00,Monitor 27,Eletrônicos,1,1800.00,Nordeste,CANCELADA
T005,2026-02-02 10:20:00,Mouse Gamer,Periféricos,4,150.00,Sudeste,CONCLUIDA
T006,2026-02-30 10:00:00,Webcam HD,Periféricos,2,250.00,Sul,CONCLUIDA
T007,2026-01-22 12:00:00,,Eletrônicos,-1,abc,Sul,DESCONHECIDO
T008,2026-01-25 08:00:00,Cadeira Ergonômica,Móveis,2,1200.00
T009,2026-01-28 18:10:00,SSD 1TB,Eletrônicos,3,420.00,Sul,CONCLUIDA,EXTRA
"""

    analisador = AnalisadorVendas()
    analisador.carregar_texto(CSV_EXEMPLO)

    relatorio = analisador.gerar_relatorio(
        data_inicio=date(2026, 1, 1),
        data_fim=date(2026, 1, 31),
        status=StatusVenda.CONCLUIDA,
        top_n=3,
        criterio_ranking=CriterioRanking.AMBOS,
    )

    print(relatorio.to_text())
    print("\n--- REPRESENTAÇÃO JSON ---")
    print(relatorio.to_json(indent=2))
