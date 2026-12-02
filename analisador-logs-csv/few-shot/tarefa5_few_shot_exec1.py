"""Sistema de análise de logs e vendas em formato CSV."""

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from io import StringIO
from pathlib import Path
from typing import Any
import csv
import json
import math
import unicodedata


TOP_N_PADRAO = 5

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

ALIASES_COLUNAS: dict[str, str] = {
    "id": "id_transacao",
    "identificador": "id_transacao",
    "transacao": "id_transacao",
    "id_transacao": "id_transacao",
    "data": "data_hora",
    "data_hora": "data_hora",
    "datahora": "data_hora",
    "produto": "produto",
    "categoria": "categoria",
    "quantidade": "quantidade",
    "qtd": "quantidade",
    "preco": "preco_unitario",
    "preco_unitario": "preco_unitario",
    "valor_unitario": "preco_unitario",
    "regiao": "regiao",
    "status": "status",
}

FORMATOS_DATA_HORA: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%Y-%m-%dT%H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
)


class StatusVenda(Enum):
    """Status possíveis para uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    ESTORNADA = "estornada"


class CriterioRanking(Enum):
    """Critérios disponíveis para ordenação do ranking de produtos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"


class ErroAnalisadorVendas(Exception):
    """Exceção base para erros de domínio do analisador de vendas."""


class ArquivoVendasError(ErroAnalisadorVendas):
    """Lançada quando o arquivo ou conteúdo CSV não pode ser lido ou possui cabeçalho inválido."""


class FiltroInvalidoError(ErroAnalisadorVendas):
    """Lançada quando parâmetros de filtragem ou ranqueamento são inválidos."""


def _normalizar_chave(texto: str) -> str:
    """Remove acentos, espaços externos e padroniza texto em minúsculas."""
    sem_acentos = "".join(
        caractere
        for caractere in unicodedata.normalize("NFKD", texto.strip())
        if not unicodedata.combining(caractere)
    )
    return sem_acentos.casefold()


def _normalizar_datetime(data_hora: datetime) -> datetime:
    """Converte datetimes com fuso horário para UTC ingênuo para comparações uniformes."""
    if data_hora.tzinfo is not None:
        return data_hora.astimezone(timezone.utc).replace(tzinfo=None)
    return data_hora


_MAPA_STATUS: dict[str, StatusVenda] = {
    _normalizar_chave(status.value): status for status in StatusVenda
}


@dataclass(frozen=True)
class ErroRegistro:
    """Representa a rejeição de uma linha inválida durante a leitura do CSV."""

    numero_linha: int
    dados_brutos: str
    motivo: str

    def to_dict(self) -> dict[str, Any]:
        """Converte o registro de erro em dicionário serializável."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class RegistroVenda:
    """Representa uma transação de venda validada."""

    id_transacao: str
    data_hora: datetime
    produto: str
    categoria: str
    quantidade: int
    preco_unitario: float
    regiao: str
    status: StatusVenda

    @property
    def valor_total(self) -> float:
        """Calcula o valor monetário total da transação."""
        return round(self.quantidade * self.preco_unitario, 2)


@dataclass(frozen=True)
class FiltroVendas:
    """Critérios opcionais para filtragem de registros de vendas."""

    data_inicio: datetime | None = None
    data_fim: datetime | None = None
    categoria: str | None = None
    regiao: str | None = None
    status: StatusVenda | None = None

    def __post_init__(self) -> None:
        if (
            self.data_inicio is not None
            and self.data_fim is not None
            and _normalizar_datetime(self.data_inicio) > _normalizar_datetime(self.data_fim)
        ):
            raise FiltroInvalidoError(
                "A data de início não pode ser posterior à data de fim."
            )


@dataclass(frozen=True)
class PeriodoAnalise:
    """Descreve o recorte temporal e os filtros aplicados na análise."""

    filtro_inicio: datetime | None
    filtro_fim: datetime | None
    primeira_venda: datetime | None
    ultima_venda: datetime | None
    categoria: str | None = None
    regiao: str | None = None
    status: StatusVenda | None = None

    def to_dict(self) -> dict[str, Any]:
        """Converte o período e os filtros aplicados em dicionário."""
        return {
            "filtro_inicio": self.filtro_inicio.isoformat() if self.filtro_inicio else None,
            "filtro_fim": self.filtro_fim.isoformat() if self.filtro_fim else None,
            "primeira_venda": self.primeira_venda.isoformat() if self.primeira_venda else None,
            "ultima_venda": self.ultima_venda.isoformat() if self.ultima_venda else None,
            "filtros_aplicados": {
                "categoria": self.categoria,
                "regiao": self.regiao,
                "status": self.status.value if self.status else None,
            },
        }


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas consolidadas calculadas sobre transações filtradas."""

    receita_total: float
    quantidade_total: int
    transacoes_validas: int
    ticket_medio: float

    def to_dict(self) -> dict[str, Any]:
        """Converte as métricas gerais em dicionário."""
        return {
            "receita_total": self.receita_total,
            "quantidade_total": self.quantidade_total,
            "transacoes_validas": self.transacoes_validas,
            "ticket_medio": self.ticket_medio,
        }


@dataclass(frozen=True)
class AgregacaoGrupo:
    """Totais agregados por categoria ou região."""

    nome: str
    receita: float
    quantidade: int
    transacoes: int

    def to_dict(self) -> dict[str, Any]:
        """Converte a agregação do grupo em dicionário."""
        return {
            "receita": self.receita,
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Representa um produto classificado no ranking de vendas."""

    posicao: int
    produto: str
    receita: float
    quantidade: int
    transacoes: int

    def to_dict(self) -> dict[str, Any]:
        """Converte o item do ranking em dicionário."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "receita": self.receita,
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class QualidadeDados:
    """Sumário da qualidade dos dados importados e detalhamento de falhas."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: list[ErroRegistro] = field(default_factory=list)

    @property
    def taxa_sucesso_percentual(self) -> float:
        """Calcula o percentual de linhas válidas dentre as processadas."""
        if self.linhas_processadas == 0:
            return 0.0
        return round((self.linhas_validas / self.linhas_processadas) * 100.0, 2)

    def to_dict(self) -> dict[str, Any]:
        """Converte o sumário de qualidade de dados em dicionário."""
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "taxa_sucesso_percentual": self.taxa_sucesso_percentual,
            "erros": [erro.to_dict() for erro in self.erros],
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado com métricas, detalhamentos e qualidade dos dados."""

    periodo: PeriodoAnalise
    metricas_gerais: MetricasGerais
    por_categoria: dict[str, AgregacaoGrupo]
    por_regiao: dict[str, AgregacaoGrupo]
    ranking_por_receita: list[ItemRankingProduto]
    ranking_por_quantidade: list[ItemRankingProduto]
    qualidade_dados: QualidadeDados

    def to_dict(self) -> dict[str, Any]:
        """Retorna o relatório completo como dicionário estruturado."""
        return {
            "periodo_analisado": self.periodo.to_dict(),
            "metricas_gerais": self.metricas_gerais.to_dict(),
            "detalhamento_por_categoria": {
                nome: grupo.to_dict() for nome, grupo in self.por_categoria.items()
            },
            "detalhamento_por_regiao": {
                nome: grupo.to_dict() for nome, grupo in self.por_regiao.items()
            },
            "ranking_produtos": {
                "por_receita": [item.to_dict() for item in self.ranking_por_receita],
                "por_quantidade": [item.to_dict() for item in self.ranking_por_quantidade],
            },
            "qualidade_dados": self.qualidade_dados.to_dict(),
        }

    def to_json(self, indent: int = 2, ensure_ascii: bool = False) -> str:
        """Serializa o relatório estruturado em formato JSON."""
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=ensure_ascii)

    def to_text(self) -> str:
        """Gera representação textual legível e formatada do relatório."""
        separador = "=" * 60
        linhas = [
            separador,
            "RELATÓRIO DE ANÁLISE DE VENDAS",
            separador,
            "Período Analisado:",
            f"  Filtro de início : {self._formatar_data(self.periodo.filtro_inicio, 'Sem limite')}",
            f"  Filtro de fim    : {self._formatar_data(self.periodo.filtro_fim, 'Sem limite')}",
            f"  Primeira venda   : {self._formatar_data(self.periodo.primeira_venda, 'N/A')}",
            f"  Última venda     : {self._formatar_data(self.periodo.ultima_venda, 'N/A')}",
            f"  Categoria        : {self.periodo.categoria if self.periodo.categoria is not None else 'Todas'}",
            f"  Região           : {self.periodo.regiao if self.periodo.regiao is not None else 'Todas'}",
            f"  Status           : {self.periodo.status.value if self.periodo.status is not None else 'Todos'}",
            "",
            "Métricas Gerais:",
            f"  Receita total      : R$ {self.metricas_gerais.receita_total:.2f}",
            f"  Itens vendidos     : {self.metricas_gerais.quantidade_total}",
            f"  Transações válidas : {self.metricas_gerais.transacoes_validas}",
            f"  Ticket médio       : R$ {self.metricas_gerais.ticket_medio:.2f}",
        ]

        linhas.extend(self._formatar_grupos("Detalhamento por Categoria:", self.por_categoria))
        linhas.extend(self._formatar_grupos("Detalhamento por Região:", self.por_regiao))
        linhas.extend(
            self._formatar_ranking(
                "Ranking de Produtos (Top por Receita):",
                self.ranking_por_receita,
                CriterioRanking.RECEITA,
            )
        )
        linhas.extend(
            self._formatar_ranking(
                "Ranking de Produtos (Top por Quantidade):",
                self.ranking_por_quantidade,
                CriterioRanking.QUANTIDADE,
            )
        )

        linhas.extend(
            [
                "",
                "Qualidade dos Dados:",
                f"  Linhas processadas : {self.qualidade_dados.linhas_processadas}",
                f"  Linhas válidas     : {self.qualidade_dados.linhas_validas}",
                f"  Linhas inválidas   : {self.qualidade_dados.linhas_invalidas}",
                f"  Taxa de sucesso    : {self.qualidade_dados.taxa_sucesso_percentual:.2f}%",
            ]
        )
        if not self.qualidade_dados.erros:
            linhas.append("  Erros registrados  : Nenhum erro encontrado.")
        else:
            linhas.append("  Erros registrados:")
            for erro in self.qualidade_dados.erros:
                linhas.append(
                    f"    - Linha {erro.numero_linha}: {erro.motivo} | Dados: {erro.dados_brutos}"
                )

        linhas.append(separador)
        return "\n".join(linhas)

    def __str__(self) -> str:
        return self.to_text()

    @staticmethod
    def _formatar_data(data: datetime | None, padrao: str) -> str:
        """Formata um datetime opcional para exibição textual."""
        return data.strftime("%Y-%m-%d %H:%M:%S") if data is not None else padrao

    @staticmethod
    def _formatar_grupos(titulo: str, grupos: dict[str, AgregacaoGrupo]) -> list[str]:
        """Formata uma seção de detalhamento por grupo."""
        linhas = ["", titulo]
        if not grupos:
            linhas.append("  (Nenhum registro encontrado)")
            return linhas
        for nome, grupo in grupos.items():
            linhas.append(
                f"  - {nome}: R$ {grupo.receita:.2f} | "
                f"{grupo.quantidade} un. | {grupo.transacoes} transação(ões)"
            )
        return linhas

    @staticmethod
    def _formatar_ranking(
        titulo: str,
        itens: list[ItemRankingProduto],
        criterio: CriterioRanking,
    ) -> list[str]:
        """Formata uma seção de ranking de produtos."""
        linhas = ["", titulo]
        if not itens:
            linhas.append("  (Nenhum produto encontrado)")
            return linhas
        for item in itens:
            if criterio == CriterioRanking.RECEITA:
                detalhe = f"R$ {item.receita:.2f} ({item.quantidade} un., {item.transacoes} transação(ões))"
            else:
                detalhe = f"{item.quantidade} un. (R$ {item.receita:.2f}, {item.transacoes} transação(ões))"
            linhas.append(f"  {item.posicao}. {item.produto} — {detalhe}")
        return linhas


class _LeitorLinhasRastreado:
    """Iterador de linhas que preserva conteúdo bruto e numeração física para o módulo csv."""

    def __init__(self, fluxo: Iterable[str]) -> None:
        self._iterador = iter(fluxo)
        self.numero_linha_atual = 0
        self.buffer_bruto: list[str] = []

    def __iter__(self) -> Iterator[str]:
        return self

    def __next__(self) -> str:
        linha = next(self._iterador)
        self.numero_linha_atual += 1
        self.buffer_bruto.append(linha.rstrip("\r\n"))
        return linha

    def iniciar_registro(self) -> None:
        """Limpa o buffer antes da leitura do próximo registro CSV."""
        self.buffer_bruto.clear()

    def linha_inicial_registro(self) -> int:
        """Retorna o número da linha inicial do último registro lido."""
        return self.numero_linha_atual - len(self.buffer_bruto) + 1

    def dados_brutos_registro(self) -> str:
        """Retorna a representação textual bruta do último registro lido."""
        return "\n".join(self.buffer_bruto)


class AnalisadorVendas:
    """Gerencia importação resiliente, filtragem, agregação e relatórios de vendas CSV."""

    def __init__(self) -> None:
        self._registros: list[RegistroVenda] = []
        self._erros: list[ErroRegistro] = []
        self._linhas_processadas = 0

    @property
    def registros(self) -> list[RegistroVenda]:
        """Retorna cópia dos registros de vendas válidos carregados."""
        return list(self._registros)

    @property
    def erros(self) -> list[ErroRegistro]:
        """Retorna cópia dos erros registrados durante a importação."""
        return list(self._erros)

    @property
    def qualidade_dados(self) -> QualidadeDados:
        """Retorna o sumário atual da qualidade dos dados carregados."""
        return QualidadeDados(
            linhas_processadas=self._linhas_processadas,
            linhas_validas=len(self._registros),
            linhas_invalidas=len(self._erros),
            erros=list(self._erros),
        )

    def limpar(self) -> None:
        """Remove todos os registros e erros armazenados no analisador."""
        self._registros.clear()
        self._erros.clear()
        self._linhas_processadas = 0

    def carregar_arquivo(
        self,
        caminho: str | Path,
        delimitador: str = ",",
        encoding: str = "utf-8",
        acumular: bool = False,
    ) -> QualidadeDados:
        """Carrega e valida registros de vendas de um arquivo CSV em disco."""
        self._validar_delimitador(delimitador)
        caminho_arquivo = Path(caminho)

        try:
            with caminho_arquivo.open("r", encoding=encoding, newline="") as arquivo:
                return self._processar_fluxo(
                    arquivo,
                    delimitador=delimitador,
                    acumular=acumular,
                )
        except FileNotFoundError as exc:
            raise ArquivoVendasError(f"Arquivo CSV não encontrado: {caminho_arquivo}.") from exc
        except UnicodeDecodeError as exc:
            raise ArquivoVendasError(
                f"Falha ao decodificar '{caminho_arquivo}' com encoding '{encoding}': {exc}"
            ) from exc
        except OSError as exc:
            raise ArquivoVendasError(
                f"Erro ao acessar o arquivo CSV '{caminho_arquivo}': {exc}"
            ) from exc

    def carregar_texto(
        self,
        conteudo: str,
        delimitador: str = ",",
        acumular: bool = False,
    ) -> QualidadeDados:
        """Carrega e valida registros de vendas a partir de texto CSV em memória."""
        if not isinstance(conteudo, str):
            raise ArquivoVendasError("O conteúdo CSV deve ser uma string.")
        self._validar_delimitador(delimitador)

        fluxo = StringIO(conteudo, newline="")
        return self._processar_fluxo(fluxo, delimitador=delimitador, acumular=acumular)

    def filtrar(self, filtro: FiltroVendas | None = None) -> list[RegistroVenda]:
        """Filtra os registros válidos por período, categoria, região e status."""
        if filtro is None:
            return list(self._registros)

        inicio = _normalizar_datetime(filtro.data_inicio) if filtro.data_inicio else None
        fim = _normalizar_datetime(filtro.data_fim) if filtro.data_fim else None
        categoria_alvo = (
            _normalizar_chave(filtro.categoria) if filtro.categoria is not None else None
        )
        regiao_alvo = (
            _normalizar_chave(filtro.regiao) if filtro.regiao is not None else None
        )

        resultado: list[RegistroVenda] = []
        for registro in self._registros:
            if inicio is not None and registro.data_hora < inicio:
                continue
            if fim is not None and registro.data_hora > fim:
                continue
            if categoria_alvo is not None and _normalizar_chave(registro.categoria) != categoria_alvo:
                continue
            if regiao_alvo is not None and _normalizar_chave(registro.regiao) != regiao_alvo:
                continue
            if filtro.status is not None and registro.status != filtro.status:
                continue
            resultado.append(registro)

        return resultado

    def calcular_metricas(
        self,
        registros: Sequence[RegistroVenda] | None = None,
    ) -> MetricasGerais:
        """Calcula métricas consolidadas sobre os registros informados ou todos os válidos."""
        alvo = self._registros if registros is None else registros
        total_transacoes = len(alvo)
        if total_transacoes == 0:
            return MetricasGerais(
                receita_total=0.0,
                quantidade_total=0,
                transacoes_validas=0,
                ticket_medio=0.0,
            )

        receita_bruta = sum(item.quantidade * item.preco_unitario for item in alvo)
        quantidade_total = sum(item.quantidade for item in alvo)
        return MetricasGerais(
            receita_total=round(receita_bruta, 2),
            quantidade_total=quantidade_total,
            transacoes_validas=total_transacoes,
            ticket_medio=round(receita_bruta / total_transacoes, 2),
        )

    def agregar_por_categoria(
        self,
        registros: Sequence[RegistroVenda] | None = None,
    ) -> dict[str, AgregacaoGrupo]:
        """Agrega receita, quantidade e transações por categoria."""
        alvo = self._registros if registros is None else registros
        return self._agregar_por_chave(alvo, lambda registro: registro.categoria)

    def agregar_por_regiao(
        self,
        registros: Sequence[RegistroVenda] | None = None,
    ) -> dict[str, AgregacaoGrupo]:
        """Agrega receita, quantidade e transações por região."""
        alvo = self._registros if registros is None else registros
        return self._agregar_por_chave(alvo, lambda registro: registro.regiao)

    def ranking_produtos(
        self,
        registros: Sequence[RegistroVenda] | None = None,
        top_n: int = TOP_N_PADRAO,
        criterio: CriterioRanking = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Gera o ranking top-N dos produtos mais vendidos por receita ou quantidade."""
        if top_n <= 0:
            raise FiltroInvalidoError("O parâmetro top_n deve ser maior que zero.")

        alvo = self._registros if registros is None else registros
        acumulado: dict[str, list[Any]] = defaultdict(lambda: [0.0, 0, 0])

        for registro in alvo:
            dados = acumulado[registro.produto]
            dados[0] += registro.quantidade * registro.preco_unitario
            dados[1] += registro.quantidade
            dados[2] += 1

        if criterio == CriterioRanking.RECEITA:
            chave_ordenacao = lambda par: (-par[1][0], -par[1][1], par[0].casefold())
        else:
            chave_ordenacao = lambda par: (-par[1][1], -par[1][0], par[0].casefold())

        ordenados = sorted(acumulado.items(), key=chave_ordenacao)[:top_n]
        return [
            ItemRankingProduto(
                posicao=indice,
                produto=produto,
                receita=round(valores[0], 2),
                quantidade=valores[1],
                transacoes=valores[2],
            )
            for indice, (produto, valores) in enumerate(ordenados, start=1)
        ]

    def gerar_relatorio(
        self,
        filtro: FiltroVendas | None = None,
        top_n: int = TOP_N_PADRAO,
    ) -> RelatorioVendas:
        """Gera o relatório estruturado completo aplicando o filtro e top-N informados."""
        if top_n <= 0:
            raise FiltroInvalidoError("O parâmetro top_n deve ser maior que zero.")

        registros_filtrados = self.filtrar(filtro)
        filtro_efetivo = filtro or FiltroVendas()
        datas = [registro.data_hora for registro in registros_filtrados]

        periodo = PeriodoAnalise(
            filtro_inicio=(
                _normalizar_datetime(filtro_efetivo.data_inicio)
                if filtro_efetivo.data_inicio is not None
                else None
            ),
            filtro_fim=(
                _normalizar_datetime(filtro_efetivo.data_fim)
                if filtro_efetivo.data_fim is not None
                else None
            ),
            primeira_venda=min(datas) if datas else None,
            ultima_venda=max(datas) if datas else None,
            categoria=(
                filtro_efetivo.categoria.strip()
                if filtro_efetivo.categoria is not None
                else None
            ),
            regiao=(
                filtro_efetivo.regiao.strip()
                if filtro_efetivo.regiao is not None
                else None
            ),
            status=filtro_efetivo.status,
        )

        return RelatorioVendas(
            periodo=periodo,
            metricas_gerais=self.calcular_metricas(registros_filtrados),
            por_categoria=self.agregar_por_categoria(registros_filtrados),
            por_regiao=self.agregar_por_regiao(registros_filtrados),
            ranking_por_receita=self.ranking_produtos(
                registros_filtrados,
                top_n=top_n,
                criterio=CriterioRanking.RECEITA,
            ),
            ranking_por_quantidade=self.ranking_produtos(
                registros_filtrados,
                top_n=top_n,
                criterio=CriterioRanking.QUANTIDADE,
            ),
            qualidade_dados=self.qualidade_dados,
        )

    def _processar_fluxo(
        self,
        fluxo: Iterable[str],
        delimitador: str,
        acumular: bool,
    ) -> QualidadeDados:
        """Lê cabeçalho e linhas do CSV preservando erros sem interromper o processamento."""
        rastreador = _LeitorLinhasRastreado(fluxo)
        leitor_csv = csv.reader(rastreador, delimiter=delimitador)

        mapa_indices, total_colunas = self._extrair_cabecalho(leitor_csv, rastreador)

        novos_registros: list[RegistroVenda] = []
        novos_erros: list[ErroRegistro] = []
        linhas_lidas = 0

        while True:
            rastreador.iniciar_registro()
            try:
                linha = next(leitor_csv)
            except StopIteration:
                break
            except csv.Error as exc:
                linhas_lidas += 1
                numero_linha = (
                    rastreador.linha_inicial_registro()
                    if rastreador.buffer_bruto
                    else rastreador.numero_linha_atual + 1
                )
                novos_erros.append(
                    ErroRegistro(
                        numero_linha=numero_linha,
                        dados_brutos=rastreador.dados_brutos_registro(),
                        motivo=f"Erro de formatação CSV: {exc}",
                    )
                )
                continue

            if not linha:
                continue

            linhas_lidas += 1
            numero_linha = rastreador.linha_inicial_registro()
            dados_brutos = rastreador.dados_brutos_registro()

            resultado = self._validar_e_construir_registro(
                linha=linha,
                mapa_indices=mapa_indices,
                total_colunas=total_colunas,
                delimitador=delimitador,
            )
            if isinstance(resultado, str):
                novos_erros.append(
                    ErroRegistro(
                        numero_linha=numero_linha,
                        dados_brutos=dados_brutos,
                        motivo=resultado,
                    )
                )
            else:
                novos_registros.append(resultado)

        if not acumular:
            self.limpar()

        self._registros.extend(novos_registros)
        self._erros.extend(novos_erros)
        self._linhas_processadas += linhas_lidas
        return self.qualidade_dados

    def _extrair_cabecalho(
        self,
        leitor_csv: Iterator[list[str]],
        rastreador: _LeitorLinhasRastreado,
    ) -> tuple[dict[str, int], int]:
        """Lê e valida o cabeçalho do CSV mapeando os índices das colunas obrigatórias."""
        cabecalho: list[str] | None = None
        while True:
            rastreador.iniciar_registro()
            try:
                linha = next(leitor_csv)
            except StopIteration:
                break
            except csv.Error as exc:
                raise ArquivoVendasError(f"Cabeçalho CSV malformado: {exc}") from exc

            if linha:
                cabecalho = linha
                break

        if cabecalho is None:
            raise ArquivoVendasError("Conteúdo CSV vazio ou sem cabeçalho.")

        cabecalho[0] = cabecalho[0].lstrip("\ufeff")
        mapa_indices: dict[str, int] = {}

        for indice, nome_coluna in enumerate(cabecalho):
            chave_normalizada = _normalizar_chave(nome_coluna)
            nome_canonico = ALIASES_COLUNAS.get(chave_normalizada)
            if nome_canonico is None:
                continue
            if nome_canonico in mapa_indices:
                raise ArquivoVendasError(
                    f"Coluna duplicada no cabeçalho: '{nome_canonico}'."
                )
            mapa_indices[nome_canonico] = indice

        colunas_faltantes = [
            coluna for coluna in COLUNAS_OBRIGATORIAS if coluna not in mapa_indices
        ]
        if colunas_faltantes:
            raise ArquivoVendasError(
                f"Colunas obrigatórias ausentes no cabeçalho: {', '.join(colunas_faltantes)}."
            )

        return mapa_indices, len(cabecalho)

    def _validar_e_construir_registro(
        self,
        linha: list[str],
        mapa_indices: dict[str, int],
        total_colunas: int,
        delimitador: str,
    ) -> RegistroVenda | str:
        """Valida uma linha de dados e retorna RegistroVenda ou o motivo da rejeição."""
        if len(linha) != total_colunas:
            tipo_erro = "colunas faltantes" if len(linha) < total_colunas else "colunas extras"
            return (
                f"Estrutura inválida ({tipo_erro}): "
                f"esperado {total_colunas} coluna(s), encontrado {len(linha)}."
            )

        valores = {
            campo: linha[indice].strip()
            for campo, indice in mapa_indices.items()
        }

        motivos: list[str] = []
        campos_vazios = [campo for campo in COLUNAS_OBRIGATORIAS if not valores[campo]]
        if campos_vazios:
            motivos.append(
                f"Campo(s) obrigatório(s) vazio(s): {', '.join(campos_vazios)}."
            )

        data_hora: datetime | None = None
        if valores["data_hora"]:
            try:
                data_hora = self._parsear_data_hora(valores["data_hora"])
            except ValueError as exc:
                motivos.append(str(exc))

        quantidade: int | None = None
        if valores["quantidade"]:
            try:
                quantidade = self._parsear_quantidade(valores["quantidade"])
            except ValueError as exc:
                motivos.append(str(exc))

        preco_unitario: float | None = None
        if valores["preco_unitario"]:
            try:
                preco_unitario = self._parsear_preco(valores["preco_unitario"], delimitador)
            except ValueError as exc:
                motivos.append(str(exc))

        status: StatusVenda | None = None
        if valores["status"]:
            status = _MAPA_STATUS.get(_normalizar_chave(valores["status"]))
            if status is None:
                motivos.append(f"Status desconhecido: '{valores['status']}'.")

        if motivos:
            return " ".join(motivos)

        assert data_hora is not None
        assert quantidade is not None
        assert preco_unitario is not None
        assert status is not None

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

    def _agregar_por_chave(
        self,
        registros: Sequence[RegistroVenda],
        extrair_chave: Callable[[RegistroVenda], str],
    ) -> dict[str, AgregacaoGrupo]:
        """Agrupa registros segundo uma função extratora de chave e ordena por receita."""
        acumulado: dict[str, list[Any]] = defaultdict(lambda: [0.0, 0, 0])
        for registro in registros:
            chave = extrair_chave(registro)
            dados = acumulado[chave]
            dados[0] += registro.quantidade * registro.preco_unitario
            dados[1] += registro.quantidade
            dados[2] += 1

        ordenados = sorted(
            acumulado.items(),
            key=lambda par: (-par[1][0], -par[1][1], par[0].casefold()),
        )
        return {
            nome: AgregacaoGrupo(
                nome=nome,
                receita=round(valores[0], 2),
                quantidade=valores[1],
                transacoes=valores[2],
            )
            for nome, valores in ordenados
        }

    @staticmethod
    def _validar_delimitador(delimitador: str) -> None:
        """Valida que o delimitador CSV possui exatamente um caractere."""
        if not isinstance(delimitador, str) or len(delimitador) != 1:
            raise ValueError("O delimitador deve ser uma string de exatamente um caractere.")

    @staticmethod
    def _parsear_data_hora(valor: str) -> datetime:
        """Converte uma string de data/hora nos formatos aceitos para datetime."""
        texto = valor.strip()
        texto_iso = f"{texto[:-1]}+00:00" if texto.endswith(("Z", "z")) else texto

        try:
            return _normalizar_datetime(datetime.fromisoformat(texto_iso))
        except ValueError:
            pass

        for formato in FORMATOS_DATA_HORA:
            try:
                return datetime.strptime(texto, formato)
            except ValueError:
                continue

        raise ValueError(f"Data/hora em formato inválido: '{valor}'.")

    @staticmethod
    def _parsear_quantidade(valor: str) -> int:
        """Converte e valida quantidade como número inteiro positivo."""
        if "_" in valor:
            raise ValueError(f"Quantidade inválida: '{valor}'.")
        try:
            quantidade = int(valor)
        except ValueError as exc:
            raise ValueError(f"Quantidade inválida (não conversível para inteiro): '{valor}'.") from exc

        if quantidade <= 0:
            raise ValueError(f"Quantidade deve ser maior que zero (recebido {quantidade}).")
        return quantidade

    @staticmethod
    def _parsear_preco(valor: str, delimitador: str) -> float:
        """Converte e valida preço unitário como número real positivo e finito."""
        if "_" in valor:
            raise ValueError(f"Preço unitário inválido: '{valor}'.")

        texto = valor
        if delimitador == ";" and "," in texto and "." not in texto:
            texto = texto.replace(",", ".")

        try:
            preco = float(texto)
        except ValueError as exc:
            raise ValueError(f"Preço unitário inválido (não conversível): '{valor}'.") from exc

        if not math.isfinite(preco) or preco <= 0:
            raise ValueError(
                f"Preço unitário deve ser maior que zero e finito (recebido '{valor}')."
            )
        return preco
