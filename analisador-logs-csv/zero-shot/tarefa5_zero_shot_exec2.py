from __future__ import annotations

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from functools import cmp_to_key
import io
import json
from pathlib import Path
import re
from typing import Any, Iterable, Iterator, Mapping, Sequence, TextIO
import unicodedata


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
    "id_da_transacao": "id_transacao",
    "transacao_id": "id_transacao",
    "transaction_id": "id_transacao",
    "id_venda": "id_transacao",
    "codigo_transacao": "id_transacao",
    "id": "id_transacao",
    "data_hora": "data_hora",
    "data_da_venda": "data_hora",
    "data_venda": "data_hora",
    "data_transacao": "data_hora",
    "data": "data_hora",
    "datetime": "data_hora",
    "timestamp": "data_hora",
    "date": "data_hora",
    "produto": "produto",
    "nome_produto": "produto",
    "nome_do_produto": "produto",
    "product": "produto",
    "product_name": "produto",
    "item": "produto",
    "categoria": "categoria",
    "categoria_produto": "categoria",
    "category": "categoria",
    "quantidade": "quantidade",
    "qtd": "quantidade",
    "qtde": "quantidade",
    "quantity": "quantidade",
    "qty": "quantidade",
    "unidades": "quantidade",
    "preco_unitario": "preco_unitario",
    "valor_unitario": "preco_unitario",
    "preco": "preco_unitario",
    "unit_price": "preco_unitario",
    "price": "preco_unitario",
    "regiao": "regiao",
    "region": "regiao",
    "area": "regiao",
    "status": "status",
    "status_venda": "status",
    "status_da_venda": "status",
    "situacao": "status",
}

_FORMATOS_DATA_HORA: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
)

_PADRAO_SOMENTE_DATA = re.compile(
    r"^(?:\d{4}[-/]\d{2}[-/]\d{2}|\d{2}/\d{2}/\d{4})$"
)
_PADRAO_INTEIRO_ASCII = re.compile(r"^[+-]?\d+$", re.ASCII)


class ErroAnaliseVendasError(Exception):
    """Exceção base para erros do sistema de análise de vendas."""


class ErroCabecalhoCSVError(ErroAnaliseVendasError, ValueError):
    """Lançada quando o cabeçalho CSV está ausente ou é inválido."""


class StatusVenda(str, Enum):
    """Status válidos reconhecidos para uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    ESTORNADA = "estornada"

    @classmethod
    def interpretar(cls, valor: str | StatusVenda) -> StatusVenda:
        """Converte uma string ou enum para o StatusVenda correspondente."""
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str):
            raise ValueError(f"Status inválido: {valor!r}")

        chave = _normalizar_identificador(valor)
        if chave in _ALIASES_STATUS:
            return _ALIASES_STATUS[chave]
        raise ValueError(f"Status desconhecido: '{valor.strip()}'")


_ALIASES_STATUS: dict[str, StatusVenda] = {
    "concluida": StatusVenda.CONCLUIDA,
    "concluido": StatusVenda.CONCLUIDA,
    "aprovada": StatusVenda.CONCLUIDA,
    "aprovado": StatusVenda.CONCLUIDA,
    "finalizada": StatusVenda.CONCLUIDA,
    "finalizado": StatusVenda.CONCLUIDA,
    "paga": StatusVenda.CONCLUIDA,
    "pago": StatusVenda.CONCLUIDA,
    "completed": StatusVenda.CONCLUIDA,
    "paid": StatusVenda.CONCLUIDA,
    "approved": StatusVenda.CONCLUIDA,
    "done": StatusVenda.CONCLUIDA,
    "pendente": StatusVenda.PENDENTE,
    "aguardando": StatusVenda.PENDENTE,
    "em_aberto": StatusVenda.PENDENTE,
    "processando": StatusVenda.PENDENTE,
    "pending": StatusVenda.PENDENTE,
    "processing": StatusVenda.PENDENTE,
    "waiting": StatusVenda.PENDENTE,
    "cancelada": StatusVenda.CANCELADA,
    "cancelado": StatusVenda.CANCELADA,
    "canceled": StatusVenda.CANCELADA,
    "cancelled": StatusVenda.CANCELADA,
    "estornada": StatusVenda.ESTORNADA,
    "estornado": StatusVenda.ESTORNADA,
    "reembolsada": StatusVenda.ESTORNADA,
    "reembolsado": StatusVenda.ESTORNADA,
    "devolvida": StatusVenda.ESTORNADA,
    "devolvido": StatusVenda.ESTORNADA,
    "refunded": StatusVenda.ESTORNADA,
    "returned": StatusVenda.ESTORNADA,
    "chargeback": StatusVenda.ESTORNADA,
}


class CriterioRanking(str, Enum):
    """Critério de ordenação para o ranking dos produtos mais vendidos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"
    AMBOS = "ambos"

    @classmethod
    def interpretar(cls, valor: str | CriterioRanking) -> CriterioRanking:
        """Converte uma string ou enum para CriterioRanking."""
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str):
            raise ValueError(f"Critério de ranking inválido: {valor!r}")
        chave = _normalizar_identificador(valor)
        for membro in cls:
            if membro.value == chave:
                return membro
        raise ValueError(
            f"Critério de ranking desconhecido: '{valor}'. "
            "Valores aceitos: 'receita', 'quantidade' ou 'ambos'."
        )


def _remover_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(ch for ch in normalizado if not unicodedata.combining(ch))


def _normalizar_identificador(texto: str) -> str:
    limpo = _remover_acentos(texto.lstrip("\ufeff").strip().lower())
    return re.sub(r"[^a-z0-9]+", "_", limpo).strip("_")


def _decimal_para_float(valor: Decimal, casas: int = 2) -> float:
    quantizador = Decimal("10") ** -casas
    return float(valor.quantize(quantizador, rounding=ROUND_HALF_UP))


def _formatar_moeda_br(valor: Decimal) -> str:
    quantizado = valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    texto = f"{quantizado:,.2f}"
    return "R$ " + texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _formatar_percentual_br(valor: Decimal) -> str:
    quantizado = valor.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return f"{quantizado:.2f}%".replace(".", ",")


def _comparar_datetimes(a: datetime, b: datetime) -> int:
    """Compara dois datetimes tratando de forma segura pares naive/aware."""
    if (a.tzinfo is None) == (b.tzinfo is None):
        if a < b:
            return -1
        if a > b:
            return 1
        return 0
    a_naive = a.replace(tzinfo=None)
    b_naive = b.replace(tzinfo=None)
    if a_naive < b_naive:
        return -1
    if a_naive > b_naive:
        return 1
    return 0


def _parse_data_hora(
    texto: str,
    formatos: tuple[str, ...] = _FORMATOS_DATA_HORA,
) -> datetime:
    valor = texto.strip()
    if not valor:
        raise ValueError("Data/hora vazia.")

    for fmt in formatos:
        try:
            return datetime.strptime(valor, fmt)
        except ValueError:
            continue

    # Suporte a strings ISO 8601 estendidas (com fuso horário ou sufixo 'Z')
    if "-" in valor:
        iso_candidato = f"{valor[:-1]}+00:00" if valor.endswith(("Z", "z")) else valor
        try:
            return datetime.fromisoformat(iso_candidato)
        except ValueError:
            pass

    raise ValueError(f"Data/hora em formato inválido: '{valor}'")


def _parse_data_filtro(
    valor: datetime | date | str,
    fim_do_dia: bool,
    formatos: tuple[str, ...] = _FORMATOS_DATA_HORA,
) -> datetime:
    if isinstance(valor, datetime):
        return valor
    if isinstance(valor, date):
        return datetime.combine(valor, time.max if fim_do_dia else time.min)
    if isinstance(valor, str):
        limpo = valor.strip()
        dt = _parse_data_hora(limpo, formatos=formatos)
        if fim_do_dia and _PADRAO_SOMENTE_DATA.fullmatch(limpo):
            return datetime.combine(dt.date(), time.max)
        return dt
    raise TypeError(f"Tipo inválido para filtro de data: {type(valor).__name__}")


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
    def receita(self) -> Decimal:
        """Retorna a receita exata da transação (quantidade * preço unitário)."""
        return self.preco_unitario * self.quantidade

    def para_dict(self) -> dict[str, Any]:
        """Serializa o registro em dicionário compatível com JSON."""
        return {
            "id_transacao": self.id_transacao,
            "data_hora": self.data_hora.isoformat(),
            "produto": self.produto,
            "categoria": self.categoria,
            "quantidade": self.quantidade,
            "preco_unitario": _decimal_para_float(self.preco_unitario),
            "receita": _decimal_para_float(self.receita),
            "regiao": self.regiao,
            "status": self.status.value,
        }


@dataclass(frozen=True)
class ErroRegistroCSV:
    """Representa uma linha CSV rejeitada durante a leitura/validação."""

    numero_linha: int
    dados_brutos: str
    motivo: str

    def para_dict(self) -> dict[str, Any]:
        """Serializa o erro em dicionário compatível com JSON."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class QualidadeDados:
    """Sumário da qualidade dos dados processados na leitura do CSV."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: tuple[ErroRegistroCSV, ...]

    @property
    def taxa_aproveitamento(self) -> Decimal:
        """Percentual de linhas válidas em relação ao total processado."""
        if self.linhas_processadas == 0:
            return Decimal("0.00")
        proporcao = (Decimal(self.linhas_validas) / Decimal(self.linhas_processadas)) * Decimal("100")
        return proporcao.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def para_dict(self) -> dict[str, Any]:
        """Serializa o sumário de qualidade e a lista de erros."""
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "taxa_aproveitamento_percentual": _decimal_para_float(self.taxa_aproveitamento),
            "erros": [erro.para_dict() for erro in self.erros],
        }


@dataclass(frozen=True)
class ResultadoLeituraCSV:
    """Resultado consolidado do carregamento de um CSV de vendas."""

    registros: tuple[RegistroVenda, ...]
    qualidade: QualidadeDados


class _RastreadorLinhas:
    """Iterador intermediário para capturar número da linha e texto bruto para csv.reader."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream
        self._linhas_atuais: list[str] = []
        self._linha_inicial: int = 1
        self._numero_linha_atual: int = 0
        self._contem_nulo: bool = False

    def __iter__(self) -> Iterator[str]:
        return self

    def __next__(self) -> str:
        linha = next(self._stream)
        self._numero_linha_atual += 1
        if not self._linhas_atuais:
            self._linha_inicial = self._numero_linha_atual

        self._linhas_atuais.append(linha.rstrip("\r\n"))

        linha_para_csv = linha
        if "\x00" in linha_para_csv:
            self._contem_nulo = True
            linha_para_csv = linha_para_csv.replace("\x00", "\ufffd")

        # Evita lookahead do estado EAT_CRNL no leitor C do módulo csv em linhas com '\r' isolado
        if linha_para_csv.endswith("\r") and not linha_para_csv.endswith("\r\n"):
            linha_para_csv = f"{linha_para_csv[:-1]}\n"

        return linha_para_csv

    def consumir_bruto(self) -> tuple[int, str, bool]:
        """Retorna (numero_linha_inicial, texto_bruto, contem_caractere_nulo) do registro atual."""
        numero = self._linha_inicial
        bruto = "\n".join(self._linhas_atuais)
        tinha_nulo = self._contem_nulo
        self._linhas_atuais.clear()
        self._contem_nulo = False
        return numero, bruto, tinha_nulo


class LeitorVendasCSV:
    """Lê e valida registros de vendas CSV a partir de arquivos em disco ou texto em memória."""

    def __init__(
        self,
        delimitador: str = ",",
        mapeamento_colunas: Mapping[str, str] | None = None,
        formatos_data: Sequence[str] | None = None,
    ) -> None:
        if len(delimitador) != 1:
            raise ValueError("O delimitador CSV deve possuir exatamente 1 caractere.")

        self._delimitador = delimitador
        self._formatos_data = tuple(formatos_data) if formatos_data else _FORMATOS_DATA_HORA
        self._aliases_colunas = dict(_ALIASES_COLUNAS)

        if mapeamento_colunas:
            for origem, destino in mapeamento_colunas.items():
                destino_norm = _normalizar_identificador(destino)
                if destino_norm not in COLUNAS_OBRIGATORIAS:
                    raise ValueError(
                        f"Coluna de destino inválida no mapeamento: '{destino}'. "
                        f"Colunas esperadas: {', '.join(COLUNAS_OBRIGATORIAS)}."
                    )
                self._aliases_colunas[_normalizar_identificador(origem)] = destino_norm

    def ler_arquivo(
        self,
        caminho: str | Path,
        encoding: str = "utf-8-sig",
    ) -> ResultadoLeituraCSV:
        """Carrega e valida registros de vendas a partir de um arquivo CSV em disco."""
        caminho_path = Path(caminho)
        with caminho_path.open("r", encoding=encoding, newline="") as arquivo:
            return self.ler_stream(arquivo)

    def ler_texto(self, conteudo: str) -> ResultadoLeituraCSV:
        """Carrega e valida registros de vendas a partir de conteúdo textual CSV em memória."""
        if not isinstance(conteudo, str):
            raise TypeError("O conteúdo CSV em memória deve ser uma string (str).")
        with io.StringIO(conteudo, newline="") as stream:
            return self.ler_stream(stream)

    def ler_stream(self, stream: TextIO) -> ResultadoLeituraCSV:
        """Processa qualquer fluxo textual CSV mantendo resiliência a linhas inválidas."""
        rastreador = _RastreadorLinhas(stream)
        leitor_csv = csv.reader(rastreador, delimiter=self._delimitador)

        cabecalho: list[str] | None = None
        for linha in leitor_csv:
            _, _, tinha_nulo = rastreador.consumir_bruto()
            if tinha_nulo:
                raise ErroCabecalhoCSVError("Cabeçalho CSV corrompido: contém caractere NUL.")
            if not linha:
                continue
            cabecalho = linha
            break

        if cabecalho is None:
            raise ErroCabecalhoCSVError("Conteúdo CSV vazio: cabeçalho não encontrado.")

        indice_colunas = self._mapear_cabecalho(cabecalho)
        total_colunas_esperadas = len(cabecalho)

        registros_validos: list[RegistroVenda] = []
        erros: list[ErroRegistroCSV] = []

        while True:
            try:
                linha = next(leitor_csv)
            except StopIteration:
                break
            except csv.Error as exc:
                numero_linha, dados_brutos, _ = rastreador.consumir_bruto()
                erros.append(
                    ErroRegistroCSV(
                        numero_linha=numero_linha,
                        dados_brutos=dados_brutos,
                        motivo=f"Erro estrutural CSV: {exc}",
                    )
                )
                continue

            numero_linha, dados_brutos, tinha_nulo = rastreador.consumir_bruto()
            resultado = self._processar_linha(
                linha=linha,
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                tinha_nulo=tinha_nulo,
                total_colunas_esperadas=total_colunas_esperadas,
                indice_colunas=indice_colunas,
            )
            if isinstance(resultado, RegistroVenda):
                registros_validos.append(resultado)
            else:
                erros.append(resultado)

        total_processadas = len(registros_validos) + len(erros)
        qualidade = QualidadeDados(
            linhas_processadas=total_processadas,
            linhas_validas=len(registros_validos),
            linhas_invalidas=len(erros),
            erros=tuple(erros),
        )
        return ResultadoLeituraCSV(
            registros=tuple(registros_validos),
            qualidade=qualidade,
        )

    def _mapear_cabecalho(self, cabecalho: Sequence[str]) -> dict[str, int]:
        indices: dict[str, int] = {}
        duplicadas: list[str] = []

        for idx, nome_bruto in enumerate(cabecalho):
            chave = _normalizar_identificador(nome_bruto)
            canonico = self._aliases_colunas.get(chave)
            if canonico is None:
                continue
            if canonico in indices:
                duplicadas.append(canonico)
            else:
                indices[canonico] = idx

        if duplicadas:
            raise ErroCabecalhoCSVError(
                f"Colunas duplicadas no cabeçalho após normalização: {', '.join(sorted(set(duplicadas)))}"
            )

        faltantes = [col for col in COLUNAS_OBRIGATORIAS if col not in indices]
        if faltantes:
            raise ErroCabecalhoCSVError(
                f"Cabeçalho CSV sem colunas obrigatórias: {', '.join(faltantes)}"
            )

        return indices

    def _processar_linha(
        self,
        linha: list[str],
        numero_linha: int,
        dados_brutos: str,
        tinha_nulo: bool,
        total_colunas_esperadas: int,
        indice_colunas: Mapping[str, int],
    ) -> RegistroVenda | ErroRegistroCSV:
        if tinha_nulo:
            return ErroRegistroCSV(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo="Linha corrompida: contém caractere NUL (\\x00).",
            )

        qtd_encontrada = len(linha)
        if qtd_encontrada == 0:
            return ErroRegistroCSV(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo=f"Linha vazia: esperadas {total_colunas_esperadas} colunas, encontradas 0.",
            )
        if qtd_encontrada < total_colunas_esperadas:
            return ErroRegistroCSV(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo=(
                    f"Colunas faltantes: esperadas {total_colunas_esperadas}, "
                    f"encontradas {qtd_encontrada}."
                ),
            )
        if qtd_encontrada > total_colunas_esperadas:
            return ErroRegistroCSV(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo=(
                    f"Colunas extras: esperadas {total_colunas_esperadas}, "
                    f"encontradas {qtd_encontrada}."
                ),
            )

        valores = {
            campo: linha[indice_colunas[campo]].strip()
            for campo in COLUNAS_OBRIGATORIAS
        }

        campos_vazios = [campo for campo in COLUNAS_OBRIGATORIAS if not valores[campo]]
        erros_validacao: list[str] = []

        if campos_vazios:
            erros_validacao.append(
                f"Campo(s) obrigatório(s) vazio(s): {', '.join(campos_vazios)}"
            )

        data_hora: datetime | None = None
        if valores["data_hora"]:
            try:
                data_hora = _parse_data_hora(valores["data_hora"], self._formatos_data)
            except ValueError as exc:
                erros_validacao.append(str(exc))

        quantidade: int | None = None
        if valores["quantidade"]:
            try:
                quantidade = self._parse_quantidade(valores["quantidade"])
            except ValueError as exc:
                erros_validacao.append(str(exc))

        preco_unitario: Decimal | None = None
        if valores["preco_unitario"]:
            try:
                preco_unitario = self._parse_preco_unitario(valores["preco_unitario"])
            except ValueError as exc:
                erros_validacao.append(str(exc))

        status: StatusVenda | None = None
        if valores["status"]:
            try:
                status = StatusVenda.interpretar(valores["status"])
            except ValueError as exc:
                erros_validacao.append(str(exc))

        if (
            erros_validacao
            or data_hora is None
            or quantidade is None
            or preco_unitario is None
            or status is None
        ):
            return ErroRegistroCSV(
                numero_linha=numero_linha,
                dados_brutos=dados_brutos,
                motivo="; ".join(erros_validacao),
            )

        return RegistroVenda(
            id_transacao=valores["id_transacao"],
            data_hora=data_hora,
            produto=valores["produto"],
            categoria=valores["categoria"],
            quantidade=quantidade,
            preco_unitario=preco_unitario,
            regiao=valores["regiao"],
            status=status,
        )

    @staticmethod
    def _parse_quantidade(valor: str) -> int:
        if "_" in valor or not _PADRAO_INTEIRO_ASCII.fullmatch(valor):
            raise ValueError(f"Quantidade não é um inteiro válido: '{valor}'")
        quantidade = int(valor)
        if quantidade <= 0:
            raise ValueError(f"Quantidade deve ser maior que zero: '{valor}'")
        return quantidade

    @staticmethod
    def _parse_preco_unitario(valor: str) -> Decimal:
        if "_" in valor:
            raise ValueError(f"Preço unitário não é numérico válido: '{valor}'")
        try:
            preco = Decimal(valor)
        except (InvalidOperation, ValueError) as exc:
            raise ValueError(f"Preço unitário não conversível para número: '{valor}'") from exc

        if not preco.is_finite():
            raise ValueError(f"Preço unitário não é um número finito: '{valor}'")
        if preco <= 0:
            raise ValueError(f"Preço unitário deve ser maior que zero: '{valor}'")
        return preco


@dataclass(frozen=True)
class FiltroVendas:
    """Encapsula critérios opcionais de filtragem por período, categoria, região e status."""

    data_inicio: datetime | None = None
    data_fim: datetime | None = None
    categorias: tuple[str, ...] | None = None
    regioes: tuple[str, ...] | None = None
    statuses: tuple[StatusVenda, ...] | None = None

    @classmethod
    def criar(
        cls,
        data_inicio: datetime | date | str | None = None,
        data_fim: datetime | date | str | None = None,
        categoria: str | Iterable[str] | None = None,
        regiao: str | Iterable[str] | None = None,
        status: StatusVenda | str | Iterable[StatusVenda | str] | None = None,
    ) -> FiltroVendas:
        """Cria um FiltroVendas normalizando datas, coleções de texto e status."""
        dt_inicio = (
            _parse_data_filtro(data_inicio, fim_do_dia=False)
            if data_inicio is not None
            else None
        )
        dt_fim = (
            _parse_data_filtro(data_fim, fim_do_dia=True)
            if data_fim is not None
            else None
        )

        if dt_inicio is not None and dt_fim is not None:
            if _comparar_datetimes(dt_inicio, dt_fim) > 0:
                raise ValueError("data_inicio não pode ser posterior a data_fim.")

        categorias_norm = cls._normalizar_criterio_texto(categoria, "categoria")
        regioes_norm = cls._normalizar_criterio_texto(regiao, "região")
        statuses_norm = cls._normalizar_criterio_status(status)

        return cls(
            data_inicio=dt_inicio,
            data_fim=dt_fim,
            categorias=categorias_norm,
            regioes=regioes_norm,
            statuses=statuses_norm,
        )

    @staticmethod
    def _normalizar_criterio_texto(
        valor: str | Iterable[str] | None,
        nome_campo: str,
    ) -> tuple[str, ...] | None:
        if valor is None:
            return None
        itens = [valor] if isinstance(valor, str) else list(valor)
        resultado: list[str] = []
        vistos: set[str] = set()
        for item in itens:
            if not isinstance(item, str):
                raise TypeError(f"Item de filtro para {nome_campo} deve ser str.")
            limpo = item.strip()
            if not limpo:
                raise ValueError(f"O critério de filtro '{nome_campo}' não pode ser vazio.")
            chave = limpo.casefold()
            if chave not in vistos:
                vistos.add(chave)
                resultado.append(limpo)
        return tuple(resultado)

    @staticmethod
    def _normalizar_criterio_status(
        valor: StatusVenda | str | Iterable[StatusVenda | str] | None,
    ) -> tuple[StatusVenda, ...] | None:
        if valor is None:
            return None
        itens = [valor] if isinstance(valor, (str, StatusVenda)) else list(valor)
        resultado: list[StatusVenda] = []
        vistos: set[StatusVenda] = set()
        for item in itens:
            status_enum = StatusVenda.interpretar(item)
            if status_enum not in vistos:
                vistos.add(status_enum)
                resultado.append(status_enum)
        return tuple(resultado)

    def corresponde(self, registro: RegistroVenda) -> bool:
        """Verifica se o registro atende a todos os critérios definidos no filtro."""
        if self.data_inicio is not None:
            if _comparar_datetimes(registro.data_hora, self.data_inicio) < 0:
                return False
        if self.data_fim is not None:
            if _comparar_datetimes(registro.data_hora, self.data_fim) > 0:
                return False
        if self.categorias is not None:
            chaves_cat = {c.casefold() for c in self.categorias}
            if registro.categoria.casefold() not in chaves_cat:
                return False
        if self.regioes is not None:
            chaves_reg = {r.casefold() for r in self.regioes}
            if registro.regiao.casefold() not in chaves_reg:
                return False
        if self.statuses is not None:
            if registro.status not in self.statuses:
                return False
        return True

    def criterios_para_dict(self) -> dict[str, Any]:
        """Retorna os critérios não temporais aplicados para inclusão em relatórios."""
        return {
            "categorias": list(self.categorias) if self.categorias is not None else None,
            "regioes": list(self.regioes) if self.regioes is not None else None,
            "status": [s.value for s in self.statuses] if self.statuses is not None else None,
        }


class FiltradorVendas:
    """Executa filtragem de coleções de RegistroVenda com base em FiltroVendas."""

    @staticmethod
    def filtrar(
        registros: Iterable[RegistroVenda],
        filtro: FiltroVendas | None = None,
    ) -> list[RegistroVenda]:
        """Retorna lista dos registros que satisfazem o filtro informado."""
        if filtro is None:
            return list(registros)
        return [registro for registro in registros if filtro.corresponde(registro)]


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas consolidadas sobre o conjunto filtrado de vendas."""

    receita_total: Decimal
    quantidade_total_itens: int
    numero_transacoes_validas: int
    ticket_medio: Decimal

    def para_dict(self) -> dict[str, Any]:
        """Serializa as métricas gerais em dicionário compatível com JSON."""
        return {
            "receita_total": _decimal_para_float(self.receita_total),
            "quantidade_total_itens": self.quantidade_total_itens,
            "numero_transacoes_validas": self.numero_transacoes_validas,
            "ticket_medio": _decimal_para_float(self.ticket_medio),
        }


@dataclass(frozen=True)
class MetricasGrupo:
    """Métricas agregadas para uma dimensão (categoria ou região)."""

    nome: str
    receita: Decimal
    quantidade: int
    numero_transacoes: int
    percentual_receita: Decimal

    def para_dict(self, chave_nome: str = "nome") -> dict[str, Any]:
        """Serializa o grupo em dicionário usando a chave de dimensão informada."""
        return {
            chave_nome: self.nome,
            "receita": _decimal_para_float(self.receita),
            "quantidade": self.quantidade,
            "numero_transacoes": self.numero_transacoes,
            "percentual_receita": _decimal_para_float(self.percentual_receita),
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Item ranqueado no top-N de produtos mais vendidos."""

    posicao: int
    produto: str
    receita: Decimal
    quantidade: int
    numero_transacoes: int

    def para_dict(self) -> dict[str, Any]:
        """Serializa o item do ranking em dicionário compatível com JSON."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "receita": _decimal_para_float(self.receita),
            "quantidade": self.quantidade,
            "numero_transacoes": self.numero_transacoes,
        }


@dataclass(frozen=True)
class ResultadoAgregacao:
    """Resultado intermediário produzido pelo AgregadorMetricas."""

    metricas_gerais: MetricasGerais
    por_categoria: tuple[MetricasGrupo, ...]
    por_regiao: tuple[MetricasGrupo, ...]
    top_n: int
    criterio_ranking: CriterioRanking
    ranking_por_receita: tuple[ItemRankingProduto, ...]
    ranking_por_quantidade: tuple[ItemRankingProduto, ...]


class AgregadorMetricas:
    """Calcula métricas gerais, agregações por categoria/região e rankings top-N."""

    def agregar(
        self,
        registros: Sequence[RegistroVenda],
        top_n: int = 10,
        criterio_ranking: CriterioRanking | str = CriterioRanking.AMBOS,
    ) -> ResultadoAgregacao:
        """Agrega todas as métricas de vendas sobre a sequência de registros fornecida."""
        if not isinstance(top_n, int) or top_n < 1:
            raise ValueError("top_n deve ser um inteiro maior ou igual a 1.")
        criterio = CriterioRanking.interpretar(criterio_ranking)

        receita_total = Decimal("0.00")
        quantidade_total = 0
        numero_transacoes = len(registros)

        for registro in registros:
            receita_total += registro.receita
            quantidade_total += registro.quantidade

        ticket_medio = (
            (receita_total / Decimal(numero_transacoes)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if numero_transacoes > 0
            else Decimal("0.00")
        )

        metricas_gerais = MetricasGerais(
            receita_total=receita_total,
            quantidade_total_itens=quantidade_total,
            numero_transacoes_validas=numero_transacoes,
            ticket_medio=ticket_medio,
        )

        por_categoria = self._agregar_dimensao(
            registros=registros,
            extrator=lambda r: r.categoria,
            receita_total=receita_total,
        )
        por_regiao = self._agregar_dimensao(
            registros=registros,
            extrator=lambda r: r.regiao,
            receita_total=receita_total,
        )

        ranking_receita: tuple[ItemRankingProduto, ...] = ()
        ranking_quantidade: tuple[ItemRankingProduto, ...] = ()

        if criterio in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            ranking_receita = self._gerar_ranking_produtos(
                registros=registros,
                top_n=top_n,
                por="receita",
            )
        if criterio in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            ranking_quantidade = self._gerar_ranking_produtos(
                registros=registros,
                top_n=top_n,
                por="quantidade",
            )

        return ResultadoAgregacao(
            metricas_gerais=metricas_gerais,
            por_categoria=por_categoria,
            por_regiao=por_regiao,
            top_n=top_n,
            criterio_ranking=criterio,
            ranking_por_receita=ranking_receita,
            ranking_por_quantidade=ranking_quantidade,
        )

    @staticmethod
    def _agregar_dimensao(
        registros: Sequence[RegistroVenda],
        extrator: Any,
        receita_total: Decimal,
    ) -> tuple[MetricasGrupo, ...]:
        acumulado: dict[str, dict[str, Any]] = {}

        for registro in registros:
            nome_original = extrator(registro)
            chave = nome_original.casefold()
            if chave not in acumulado:
                acumulado[chave] = {
                    "nome": nome_original,
                    "receita": Decimal("0.00"),
                    "quantidade": 0,
                    "transacoes": 0,
                }
            bucket = acumulado[chave]
            bucket["receita"] += registro.receita
            bucket["quantidade"] += registro.quantidade
            bucket["transacoes"] += 1

        grupos: list[MetricasGrupo] = []
        for bucket in acumulado.values():
            receita_grupo: Decimal = bucket["receita"]
            percentual = (
                ((receita_grupo / receita_total) * Decimal("100")).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
                if receita_total > 0
                else Decimal("0.00")
            )
            grupos.append(
                MetricasGrupo(
                    nome=bucket["nome"],
                    receita=receita_grupo,
                    quantidade=bucket["quantidade"],
                    numero_transacoes=bucket["transacoes"],
                    percentual_receita=percentual,
                )
            )

        grupos.sort(key=lambda g: (-g.receita, -g.quantidade, g.nome.casefold()))
        return tuple(grupos)

    @staticmethod
    def _gerar_ranking_produtos(
        registros: Sequence[RegistroVenda],
        top_n: int,
        por: str,
    ) -> tuple[ItemRankingProduto, ...]:
        acumulado: dict[str, dict[str, Any]] = defaultdict(
            lambda: {
                "produto": "",
                "receita": Decimal("0.00"),
                "quantidade": 0,
                "transacoes": 0,
            }
        )

        for registro in registros:
            chave = registro.produto.casefold()
            bucket = acumulado[chave]
            if not bucket["produto"]:
                bucket["produto"] = registro.produto
            bucket["receita"] += registro.receita
            bucket["quantidade"] += registro.quantidade
            bucket["transacoes"] += 1

        if por == "receita":
            ordenados = sorted(
                acumulado.values(),
                key=lambda b: (-b["receita"], -b["quantidade"], b["produto"].casefold()),
            )
        else:
            ordenados = sorted(
                acumulado.values(),
                key=lambda b: (-b["quantidade"], -b["receita"], b["produto"].casefold()),
            )

        return tuple(
            ItemRankingProduto(
                posicao=idx,
                produto=item["produto"],
                receita=item["receita"],
                quantidade=item["quantidade"],
                numero_transacoes=item["transacoes"],
            )
            for idx, item in enumerate(ordenados[:top_n], start=1)
        )


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Descreve o intervalo temporal solicitado e o intervalo efetivo encontrado nos dados."""

    data_inicio_filtro: datetime | None
    data_fim_filtro: datetime | None
    data_inicio_efetiva: datetime | None
    data_fim_efetiva: datetime | None
    filtros_criterios: dict[str, Any]

    def para_dict(self) -> dict[str, Any]:
        """Serializa o período analisado e critérios de filtro em dicionário."""
        return {
            "data_inicio_filtro": (
                self.data_inicio_filtro.isoformat() if self.data_inicio_filtro else None
            ),
            "data_fim_filtro": (
                self.data_fim_filtro.isoformat() if self.data_fim_filtro else None
            ),
            "data_inicio_efetiva": (
                self.data_inicio_efetiva.isoformat() if self.data_inicio_efetiva else None
            ),
            "data_fim_efetiva": (
                self.data_fim_efetiva.isoformat() if self.data_fim_efetiva else None
            ),
            "filtros_aplicados": dict(self.filtros_criterios),
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado completo com suporte a exportação dict, JSON e texto."""

    periodo: PeriodoAnalisado
    metricas_gerais: MetricasGerais
    por_categoria: tuple[MetricasGrupo, ...]
    por_regiao: tuple[MetricasGrupo, ...]
    top_n: int
    criterio_ranking: CriterioRanking
    ranking_por_receita: tuple[ItemRankingProduto, ...]
    ranking_por_quantidade: tuple[ItemRankingProduto, ...]
    qualidade_dados: QualidadeDados

    def para_dict(self) -> dict[str, Any]:
        """Retorna o relatório completo como dicionário estruturado."""
        ranking_dict: dict[str, Any] = {
            "top_n": self.top_n,
            "criterio": self.criterio_ranking.value,
        }
        if self.criterio_ranking in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            ranking_dict["por_receita"] = [
                item.para_dict() for item in self.ranking_por_receita
            ]
        if self.criterio_ranking in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            ranking_dict["por_quantidade"] = [
                item.para_dict() for item in self.ranking_por_quantidade
            ]

        return {
            "periodo_analisado": self.periodo.para_dict(),
            "metricas_gerais": self.metricas_gerais.para_dict(),
            "por_categoria": [
                grupo.para_dict(chave_nome="categoria") for grupo in self.por_categoria
            ],
            "por_regiao": [
                grupo.para_dict(chave_nome="regiao") for grupo in self.por_regiao
            ],
            "ranking_produtos": ranking_dict,
            "qualidade_dados": self.qualidade_dados.para_dict(),
        }

    def para_json(self, indent: int = 2, ensure_ascii: bool = False) -> str:
        """Retorna o relatório completo serializado em JSON."""
        return json.dumps(self.para_dict(), indent=indent, ensure_ascii=ensure_ascii)

    def para_texto(self) -> str:
        """Retorna representação textual legível do relatório completo."""
        return GeradorRelatorio.formatar_texto(self)

    def __str__(self) -> str:
        return self.para_texto()


class GeradorRelatorio:
    """Constrói instâncias de RelatorioVendas e produz formatação textual legível."""

    def gerar(
        self,
        registros_filtrados: Sequence[RegistroVenda],
        agregacao: ResultadoAgregacao,
        qualidade_dados: QualidadeDados,
        filtro: FiltroVendas | None = None,
    ) -> RelatorioVendas:
        """Consolida os resultados de filtragem, agregação e qualidade em RelatorioVendas."""
        chave_dt = cmp_to_key(_comparar_datetimes)
        if registros_filtrados:
            dt_min = min((r.data_hora for r in registros_filtrados), key=chave_dt)
            dt_max = max((r.data_hora for r in registros_filtrados), key=chave_dt)
        else:
            dt_min = None
            dt_max = None

        periodo = PeriodoAnalisado(
            data_inicio_filtro=filtro.data_inicio if filtro else None,
            data_fim_filtro=filtro.data_fim if filtro else None,
            data_inicio_efetiva=dt_min,
            data_fim_efetiva=dt_max,
            filtros_criterios=(
                filtro.criterios_para_dict()
                if filtro
                else {"categorias": None, "regioes": None, "status": None}
            ),
        )

        return RelatorioVendas(
            periodo=periodo,
            metricas_gerais=agregacao.metricas_gerais,
            por_categoria=agregacao.por_categoria,
            por_regiao=agregacao.por_regiao,
            top_n=agregacao.top_n,
            criterio_ranking=agregacao.criterio_ranking,
            ranking_por_receita=agregacao.ranking_por_receita,
            ranking_por_quantidade=agregacao.ranking_por_quantidade,
            qualidade_dados=qualidade_dados,
        )

    @classmethod
    def formatar_texto(cls, relatorio: RelatorioVendas) -> str:
        """Gera representação textual tabular e legível de um RelatorioVendas."""
        largura = 78
        separador_duplo = "=" * largura
        separador_simples = "-" * largura
        linhas: list[str] = [
            separador_duplo,
            "RELATÓRIO DE ANÁLISE DE VENDAS (CSV)".center(largura),
            separador_duplo,
        ]

        # 1. Período Analisado e Filtros
        p = relatorio.periodo
        linhas.append("1. PERÍODO ANALISADO E FILTROS")
        linhas.append(separador_simples)
        linhas.append(
            f"  Início (filtro)  : {cls._fmt_dt(p.data_inicio_filtro, 'Não especificado')}"
        )
        linhas.append(
            f"  Fim (filtro)     : {cls._fmt_dt(p.data_fim_filtro, 'Não especificado')}"
        )
        linhas.append(
            f"  Início (dados)   : {cls._fmt_dt(p.data_inicio_efetiva, 'Sem registros')}"
        )
        linhas.append(
            f"  Fim (dados)      : {cls._fmt_dt(p.data_fim_efetiva, 'Sem registros')}"
        )
        cats = p.filtros_criterios.get("categorias")
        regs = p.filtros_criterios.get("regioes")
        stats = p.filtros_criterios.get("status")
        linhas.append(f"  Categorias       : {', '.join(cats) if cats is not None else 'Todas'}")
        linhas.append(f"  Regiões          : {', '.join(regs) if regs is not None else 'Todas'}")
        linhas.append(f"  Status           : {', '.join(stats) if stats is not None else 'Todos'}")
        linhas.append("")

        # 2. Métricas Gerais
        mg = relatorio.metricas_gerais
        linhas.append("2. MÉTRICAS GERAIS (DADOS FILTRADOS)")
        linhas.append(separador_simples)
        linhas.append(f"  Receita total               : {_formatar_moeda_br(mg.receita_total)}")
        linhas.append(f"  Quantidade total de itens   : {mg.quantidade_total_itens}")
        linhas.append(f"  Transações válidas          : {mg.numero_transacoes_validas}")
        linhas.append(f"  Ticket médio                : {_formatar_moeda_br(mg.ticket_medio)}")
        linhas.append("")

        # 3. Detalhamento por Categoria
        linhas.append("3. DETALHAMENTO POR CATEGORIA")
        linhas.append(separador_simples)
        linhas.extend(cls._formatar_tabela_grupos(relatorio.por_categoria, "Categoria"))
        linhas.append("")

        # 4. Detalhamento por Região
        linhas.append("4. DETALHAMENTO POR REGIÃO")
        linhas.append(separador_simples)
        linhas.extend(cls._formatar_tabela_grupos(relatorio.por_regiao, "Região"))
        linhas.append("")

        # 5. Ranking de Produtos
        linhas.append(f"5. RANKING DE PRODUTOS MAIS VENDIDOS (TOP {relatorio.top_n})")
        linhas.append(separador_simples)
        if relatorio.criterio_ranking in (CriterioRanking.RECEITA, CriterioRanking.AMBOS):
            linhas.append("  [Por Receita]")
            linhas.extend(cls._formatar_tabela_ranking(relatorio.ranking_por_receita))
            if relatorio.criterio_ranking == CriterioRanking.AMBOS:
                linhas.append("")
        if relatorio.criterio_ranking in (CriterioRanking.QUANTIDADE, CriterioRanking.AMBOS):
            linhas.append("  [Por Quantidade]")
            linhas.extend(cls._formatar_tabela_ranking(relatorio.ranking_por_quantidade))
        linhas.append("")

        # 6. Qualidade dos Dados
        qd = relatorio.qualidade_dados
        linhas.append("6. SUMÁRIO DA QUALIDADE DOS DADOS (LEITURA CSV)")
        linhas.append(separador_simples)
        linhas.append(f"  Linhas processadas          : {qd.linhas_processadas}")
        linhas.append(f"  Linhas válidas              : {qd.linhas_validas}")
        linhas.append(f"  Linhas inválidas            : {qd.linhas_invalidas}")
        linhas.append(
            f"  Taxa de aproveitamento      : {_formatar_percentual_br(qd.taxa_aproveitamento)}"
        )

        if qd.erros:
            linhas.append("")
            linhas.append("  Detalhamento dos erros encontrados:")
            for erro in qd.erros:
                bruto_limpo = erro.dados_brutos.replace("\n", "\\n")
                linhas.append(
                    f"    - Linha {erro.numero_linha}: {erro.motivo} | Bruto: {bruto_limpo}"
                )
        else:
            linhas.append("  Nenhum erro encontrado durante o processamento.")

        linhas.append(separador_duplo)
        return "\n".join(linhas)

    @staticmethod
    def _fmt_dt(valor: datetime | None, vazio: str) -> str:
        if valor is None:
            return vazio
        return valor.strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _formatar_tabela_grupos(
        grupos: Sequence[MetricasGrupo],
        titulo_coluna: str,
    ) -> list[str]:
        if not grupos:
            return ["  Nenhum registro encontrado para os filtros aplicados."]

        largura_nome = max(len(titulo_coluna), *(len(g.nome) for g in grupos))
        largura_nome = min(max(largura_nome, 16), 28)
        cabecalho = (
            f"  {titulo_coluna:<{largura_nome}}  "
            f"{'Receita':>15}  {'% Rec.':>8}  {'Qtd':>7}  {'Trans.':>7}"
        )
        saida = [cabecalho]
        for grupo in grupos:
            nome_exib = (
                grupo.nome[: largura_nome - 3] + "..."
                if len(grupo.nome) > largura_nome
                else grupo.nome
            )
            saida.append(
                f"  {nome_exib:<{largura_nome}}  "
                f"{_formatar_moeda_br(grupo.receita):>15}  "
                f"{_formatar_percentual_br(grupo.percentual_receita):>8}  "
                f"{grupo.quantidade:>7}  "
                f"{grupo.numero_transacoes:>7}"
            )
        return saida

    @staticmethod
    def _formatar_tabela_ranking(
        itens: Sequence[ItemRankingProduto],
    ) -> list[str]:
        if not itens:
            return ["    Nenhum produto encontrado para os filtros aplicados."]

        largura_prod = max(len("Produto"), *(len(i.produto) for i in itens))
        largura_prod = min(max(largura_prod, 18), 32)
        cabecalho = (
            f"    {'#':>3}  {'Produto':<{largura_prod}}  "
            f"{'Receita':>15}  {'Qtd':>7}  {'Trans.':>7}"
        )
        saida = [cabecalho]
        for item in itens:
            nome_exib = (
                item.produto[: largura_prod - 3] + "..."
                if len(item.produto) > largura_prod
                else item.produto
            )
            saida.append(
                f"    {item.posicao:>3}  {nome_exib:<{largura_prod}}  "
                f"{_formatar_moeda_br(item.receita):>15}  "
                f"{item.quantidade:>7}  "
                f"{item.numero_transacoes:>7}"
            )
        return saida


class AnalisadorVendas:
    """Fachada principal para carga, filtragem, agregação e geração de relatórios de vendas CSV."""

    def __init__(
        self,
        leitor: LeitorVendasCSV | None = None,
        agregador: AgregadorMetricas | None = None,
        gerador_relatorio: GeradorRelatorio | None = None,
    ) -> None:
        self._leitor = leitor or LeitorVendasCSV()
        self._agregador = agregador or AgregadorMetricas()
        self._gerador_relatorio = gerador_relatorio or GeradorRelatorio()
        self._resultado_leitura: ResultadoLeituraCSV | None = None

    @property
    def carregado(self) -> bool:
        """Indica se alguma fonte CSV já foi carregada."""
        return self._resultado_leitura is not None

    @property
    def registros_validos(self) -> tuple[RegistroVenda, ...]:
        """Retorna todos os registros válidos carregados da fonte CSV atual."""
        if self._resultado_leitura is None:
            return ()
        return self._resultado_leitura.registros

    @property
    def erros(self) -> tuple[ErroRegistroCSV, ...]:
        """Retorna os erros registrados durante o carregamento do CSV atual."""
        if self._resultado_leitura is None:
            return ()
        return self._resultado_leitura.qualidade.erros

    @property
    def qualidade_dados(self) -> QualidadeDados:
        """Retorna o sumário da qualidade dos dados carregados."""
        self._garantir_dados_carregados()
        assert self._resultado_leitura is not None
        return self._resultado_leitura.qualidade

    def carregar_arquivo(
        self,
        caminho: str | Path,
        encoding: str = "utf-8-sig",
    ) -> ResultadoLeituraCSV:
        """Carrega dados de vendas de um arquivo CSV em disco."""
        self._resultado_leitura = self._leitor.ler_arquivo(caminho, encoding=encoding)
        return self._resultado_leitura

    def carregar_texto(self, conteudo: str) -> ResultadoLeituraCSV:
        """Carrega dados de vendas de uma string CSV em memória."""
        self._resultado_leitura = self._leitor.ler_texto(conteudo)
        return self._resultado_leitura

    def filtrar(
        self,
        data_inicio: datetime | date | str | None = None,
        data_fim: datetime | date | str | None = None,
        categoria: str | Iterable[str] | None = None,
        regiao: str | Iterable[str] | None = None,
        status: StatusVenda | str | Iterable[StatusVenda | str] | None = None,
    ) -> list[RegistroVenda]:
        """Filtra os registros válidos carregados por período e critérios opcionais."""
        self._garantir_dados_carregados()
        assert self._resultado_leitura is not None
        filtro = FiltroVendas.criar(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        return FiltradorVendas.filtrar(self._resultado_leitura.registros, filtro)

    def analisar(
        self,
        data_inicio: datetime | date | str | None = None,
        data_fim: datetime | date | str | None = None,
        categoria: str | Iterable[str] | None = None,
        regiao: str | Iterable[str] | None = None,
        status: StatusVenda | str | Iterable[StatusVenda | str] | None = None,
        top_n: int = 10,
        criterio_ranking: CriterioRanking | str = CriterioRanking.AMBOS,
    ) -> RelatorioVendas:
        """Executa filtragem, agregação de métricas e geração do relatório estruturado."""
        self._garantir_dados_carregados()
        assert self._resultado_leitura is not None

        filtro = FiltroVendas.criar(
            data_inicio=data_inicio,
            data_fim=data_fim,
            categoria=categoria,
            regiao=regiao,
            status=status,
        )
        registros_filtrados = FiltradorVendas.filtrar(
            self._resultado_leitura.registros,
            filtro,
        )
        agregacao = self._agregador.agregar(
            registros=registros_filtrados,
            top_n=top_n,
            criterio_ranking=criterio_ranking,
        )
        return self._gerador_relatorio.gerar(
            registros_filtrados=registros_filtrados,
            agregacao=agregacao,
            qualidade_dados=self._resultado_leitura.qualidade,
            filtro=filtro,
        )

    def _garantir_dados_carregados(self) -> None:
        if self._resultado_leitura is None:
            raise RuntimeError(
                "Nenhum dado CSV foi carregado. "
                "Chame carregar_arquivo() ou carregar_texto() antes de analisar."
            )


def _exemplo_uso() -> None:
    csv_exemplo = """id_transacao,data_hora,produto,categoria,quantidade,preco_unitario,regiao,status
TX-1001,2026-01-05 09:15:00,Notebook Pro 15,Eletrônicos,2,4500.00,Sudeste,concluida
TX-1002,2026-01-08 14:30:00,"Mouse Sem Fio, RGB",Eletrônicos,5,120.50,Sul,concluida
TX-1003,12/01/2026 11:00:00,Cadeira Ergonômica,Móveis,3,980.00,Sudeste,concluida
TX-1004,2026-01-15 16:45:00,Mesa de Escritório,Móveis,1,1250.00,Nordeste,pendente
TX-1005,2026-01-20 18:10:00,Monitor 27 4K,Eletrônicos,2,1899.90,Sul,concluida
TX-1006,2026-02-02 10:20:00,Teclado Mecânico,Eletrônicos,4,350.00,Centro-Oeste,cancelada
TX-1007,data_invalida,Webcam HD,Eletrônicos,1,220.00,Norte,concluida
TX-1008,2026-01-22 10:00:00,Headset USB,Eletrônicos,0,199.90,Sul,concluida
TX-1009,2026-01-23 11:00:00,Luminária LED,Móveis,abc,-50.00,Sudeste,concluida
TX-1010,2026-01-24 12:00:00,,Móveis,1,100.00,Sul,desconhecido
TX-1011,2026-01-25 13:00:00,Suporte Notebook,Acessórios,2,89.90,Sul
TX-1012,2026-01-26 14:00:00,Hub USB-C,Acessórios,3,149.90,Norte,concluida,campo_extra
TX-1013,2026-01-28 15:00:00,Mouse Sem Fio,Eletrônicos,3,120.50,Nordeste,concluida
"""

    analisador = AnalisadorVendas()
    analisador.carregar_texto(csv_exemplo)

    relatorio = analisador.analisar(
        data_inicio="2026-01-01",
        data_fim="2026-01-31",
        status=StatusVenda.CONCLUIDA,
        top_n=3,
        criterio_ranking=CriterioRanking.AMBOS,
    )

    print(relatorio.para_texto())
    print("\n--- SAÍDA JSON ---")
    print(relatorio.para_json())


if __name__ == "__main__":
    _exemplo_uso()
