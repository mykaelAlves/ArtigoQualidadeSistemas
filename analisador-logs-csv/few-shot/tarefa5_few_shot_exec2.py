"""Sistema de análise de logs e vendas em formato CSV."""

from collections.abc import Callable
import csv
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
import io
import json
import math
from pathlib import Path
from typing import Any
import unicodedata


COLUNAS_PADRAO: tuple[str, ...] = (
    "id_transacao",
    "data_hora",
    "produto",
    "categoria",
    "quantidade",
    "preco_unitario",
    "regiao",
    "status",
)

FORMATOS_DATA_HORA: tuple[str, ...] = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%d",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d/%m/%Y",
)


def _remover_acentos(texto: str) -> str:
    """Remove diacríticos de uma string para normalização."""
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(ch for ch in normalizado if not unicodedata.combining(ch))


def _normalizar_nome_coluna(nome: str) -> str:
    """Padroniza nomes de colunas removendo acentos, espaços e caixa."""
    return _remover_acentos(nome).strip().lower()


class StatusVenda(Enum):
    """Status possíveis de uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    REEMBOLSADA = "reembolsada"

    @classmethod
    def converter(cls, valor: str) -> "StatusVenda":
        """Converte uma representação textual para o enum correspondente."""
        normalizado = _remover_acentos(valor).strip().lower()
        try:
            return cls(normalizado)
        except ValueError as exc:
            raise ValueError(f"Status desconhecido: '{valor}'.") from exc


class CriterioRanking(Enum):
    """Critérios disponíveis para ordenação do ranking de produtos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"


class ErroAnalisadorVendas(Exception):
    """Exceção base para erros do analisador de vendas."""


class CabecalhoCSVError(ErroAnalisadorVendas):
    """Lançada quando o cabeçalho do CSV está ausente ou inválido."""


@dataclass(frozen=True)
class ErroRegistro:
    """Representa uma linha rejeitada durante o carregamento do CSV."""

    linha: int
    dados_brutos: str
    motivo: str

    def para_dicionario(self) -> dict[str, Any]:
        """Converte o erro de registro para dicionário serializável."""
        return {
            "linha": self.linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class RegistroVenda:
    """Representa uma transação de venda válida extraída do CSV."""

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
        """Calcula a receita bruta gerada pela transação."""
        return self.quantidade * self.preco_unitario


@dataclass(frozen=True)
class FiltroVendas:
    """Critérios opcionais para filtragem de transações válidas."""

    data_inicio: datetime | date | None = None
    data_fim: datetime | date | None = None
    categoria: str | None = None
    regiao: str | None = None
    status: StatusVenda | set[StatusVenda] | None = None


@dataclass(frozen=True)
class ResultadoLeitura:
    """Resumo quantitativo de uma operação de leitura CSV."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: tuple[ErroRegistro, ...]


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas consolidadas sobre o conjunto de vendas filtrado."""

    receita_total: float
    quantidade_total: int
    transacoes_validas: int
    ticket_medio: float

    def para_dicionario(self) -> dict[str, Any]:
        """Converte as métricas gerais para dicionário serializável."""
        return {
            "receita_total": self.receita_total,
            "quantidade_total": self.quantidade_total,
            "transacoes_validas": self.transacoes_validas,
            "ticket_medio": self.ticket_medio,
        }


@dataclass(frozen=True)
class AgregacaoSegmento:
    """Métricas agregadas por categoria, região ou produto."""

    receita: float
    quantidade: int
    transacoes: int

    def para_dicionario(self) -> dict[str, Any]:
        """Converte a agregação do segmento para dicionário serializável."""
        return {
            "receita": self.receita,
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Representa uma posição no ranking de produtos mais vendidos."""

    posicao: int
    produto: str
    quantidade: int
    receita: float

    def para_dicionario(self) -> dict[str, Any]:
        """Converte o item de ranking para dicionário serializável."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "quantidade": self.quantidade,
            "receita": self.receita,
        }


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Metadados do intervalo temporal e filtros aplicados ao relatório."""

    data_inicio: datetime | None
    data_fim: datetime | None
    primeira_venda: datetime | None
    ultima_venda: datetime | None
    categoria_filtrada: str | None = None
    regiao_filtrada: str | None = None
    status_filtrado: tuple[str, ...] | None = None

    def para_dicionario(self) -> dict[str, Any]:
        """Converte o período e filtros para dicionário serializável."""
        return {
            "data_inicio": self.data_inicio.isoformat() if self.data_inicio else None,
            "data_fim": self.data_fim.isoformat() if self.data_fim else None,
            "primeira_venda": (
                self.primeira_venda.isoformat() if self.primeira_venda else None
            ),
            "ultima_venda": (
                self.ultima_venda.isoformat() if self.ultima_venda else None
            ),
            "filtros_aplicados": {
                "categoria": self.categoria_filtrada,
                "regiao": self.regiao_filtrada,
                "status": (
                    list(self.status_filtrado)
                    if self.status_filtrado is not None
                    else None
                ),
            },
        }


@dataclass(frozen=True)
class QualidadeDados:
    """Sumário de integridade e erros encontrados nos dados carregados."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: list[ErroRegistro] = field(default_factory=list)

    def para_dicionario(self) -> dict[str, Any]:
        """Converte o sumário de qualidade para dicionário serializável."""
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "erros": [erro.para_dicionario() for erro in self.erros],
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado com métricas, segmentações, ranking e qualidade."""

    periodo: PeriodoAnalisado
    metricas_gerais: MetricasGerais
    por_categoria: dict[str, AgregacaoSegmento]
    por_regiao: dict[str, AgregacaoSegmento]
    ranking_produtos_receita: list[ItemRankingProduto]
    ranking_produtos_quantidade: list[ItemRankingProduto]
    qualidade_dados: QualidadeDados

    def para_dicionario(self) -> dict[str, Any]:
        """Converte o relatório completo para estrutura de dicionário."""
        return {
            "periodo_analisado": self.periodo.para_dicionario(),
            "metricas_gerais": self.metricas_gerais.para_dicionario(),
            "por_categoria": {
                chave: valor.para_dicionario()
                for chave, valor in self.por_categoria.items()
            },
            "por_regiao": {
                chave: valor.para_dicionario()
                for chave, valor in self.por_regiao.items()
            },
            "ranking_produtos_receita": [
                item.para_dicionario() for item in self.ranking_produtos_receita
            ],
            "ranking_produtos_quantidade": [
                item.para_dicionario() for item in self.ranking_produtos_quantidade
            ],
            "qualidade_dados": self.qualidade_dados.para_dicionario(),
        }

    def para_json(self, indent: int = 2) -> str:
        """Serializa o relatório completo em formato JSON."""
        return json.dumps(self.para_dicionario(), ensure_ascii=False, indent=indent)

    def para_texto(self) -> str:
        """Gera uma representação textual legível do relatório."""
        linhas: list[str] = [
            "=" * 64,
            "RELATÓRIO DE ANÁLISE DE VENDAS",
            "=" * 64,
            "",
            "1. PERÍODO E FILTROS",
            f"   - Início do filtro: {self._formatar_data(self.periodo.data_inicio, 'Não definido')}",
            f"   - Fim do filtro:    {self._formatar_data(self.periodo.data_fim, 'Não definido')}",
            f"   - Primeira venda:   {self._formatar_data(self.periodo.primeira_venda, 'Sem registros')}",
            f"   - Última venda:     {self._formatar_data(self.periodo.ultima_venda, 'Sem registros')}",
        ]
        if self.periodo.categoria_filtrada:
            linhas.append(f"   - Categoria:        {self.periodo.categoria_filtrada}")
        if self.periodo.regiao_filtrada:
            linhas.append(f"   - Região:           {self.periodo.regiao_filtrada}")
        if self.periodo.status_filtrado is not None:
            status_texto = (
                ", ".join(self.periodo.status_filtrado)
                if self.periodo.status_filtrado
                else "Nenhum"
            )
            linhas.append(f"   - Status:           {status_texto}")

        linhas.extend(
            [
                "",
                "2. MÉTRICAS GERAIS",
                f"   - Receita total:      R$ {self.metricas_gerais.receita_total:.2f}",
                f"   - Itens vendidos:     {self.metricas_gerais.quantidade_total}",
                f"   - Transações válidas: {self.metricas_gerais.transacoes_validas}",
                f"   - Ticket médio:       R$ {self.metricas_gerais.ticket_medio:.2f}",
                "",
                "3. DETALHAMENTO POR CATEGORIA",
            ]
        )
        self._adicionar_secao_segmentos(linhas, self.por_categoria)

        linhas.extend(["", "4. DETALHAMENTO POR REGIÃO"])
        self._adicionar_secao_segmentos(linhas, self.por_regiao)

        linhas.extend(["", "5. RANKING DE PRODUTOS (POR RECEITA)"])
        self._adicionar_secao_ranking(linhas, self.ranking_produtos_receita)

        linhas.extend(["", "6. RANKING DE PRODUTOS (POR QUANTIDADE)"])
        self._adicionar_secao_ranking(linhas, self.ranking_produtos_quantidade)

        linhas.extend(
            [
                "",
                "7. QUALIDADE DOS DADOS",
                f"   - Linhas processadas: {self.qualidade_dados.linhas_processadas}",
                f"   - Linhas válidas:     {self.qualidade_dados.linhas_validas}",
                f"   - Linhas inválidas:   {self.qualidade_dados.linhas_invalidas}",
            ]
        )
        if self.qualidade_dados.erros:
            linhas.append("   - Detalhamento dos erros:")
            for erro in self.qualidade_dados.erros:
                linhas.append(
                    f"     * Linha {erro.linha}: {erro.motivo} | Dados: {erro.dados_brutos}"
                )
        else:
            linhas.append("   - Nenhum erro de entrada registrado.")

        linhas.append("=" * 64)
        return "\n".join(linhas)

    def __str__(self) -> str:
        return self.para_texto()

    def _formatar_data(self, valor: datetime | None, padrao: str) -> str:
        """Formata um timestamp opcional para exibição textual."""
        return valor.strftime("%d/%m/%Y %H:%M:%S") if valor is not None else padrao

    def _adicionar_secao_segmentos(
        self,
        linhas: list[str],
        segmentos: dict[str, AgregacaoSegmento],
    ) -> None:
        """Anexa linhas formatadas de agregação por categoria ou região."""
        if not segmentos:
            linhas.append("   - Nenhum registro encontrado.")
            return
        for nome, dados in segmentos.items():
            linhas.append(
                f"   - {nome}: R$ {dados.receita:.2f} | "
                f"{dados.quantidade} itens | {dados.transacoes} transações"
            )

    def _adicionar_secao_ranking(
        self,
        linhas: list[str],
        ranking: list[ItemRankingProduto],
    ) -> None:
        """Anexa linhas formatadas de ranking de produtos."""
        if not ranking:
            linhas.append("   - Nenhum produto encontrado.")
            return
        for item in ranking:
            linhas.append(
                f"   {item.posicao}. {item.produto} — "
                f"R$ {item.receita:.2f} ({item.quantidade} itens)"
            )


class AnalisadorVendas:
    """Gerencia leitura resiliente, filtragem, agregação e relatórios de vendas CSV."""

    def __init__(self, mapeamento_colunas: dict[str, str] | None = None) -> None:
        self._mapeamento_colunas = self._resolver_mapeamento_colunas(mapeamento_colunas)
        self._registros: list[RegistroVenda] = []
        self._erros: list[ErroRegistro] = []

    @property
    def registros_validos(self) -> list[RegistroVenda]:
        """Retorna uma cópia da lista de registros válidos carregados."""
        return list(self._registros)

    @property
    def erros(self) -> list[ErroRegistro]:
        """Retorna uma cópia da lista de erros registrados na leitura."""
        return list(self._erros)

    @property
    def total_linhas_processadas(self) -> int:
        """Retorna o total de linhas de dados analisadas até o momento."""
        return len(self._registros) + len(self._erros)

    def limpar(self) -> None:
        """Remove todos os registros válidos e erros armazenados."""
        self._registros.clear()
        self._erros.clear()

    def carregar_arquivo(
        self,
        caminho: str | Path,
        encoding: str = "utf-8-sig",
        delimitador: str = ",",
        limpar_anteriores: bool = False,
    ) -> ResultadoLeitura:
        """Carrega registros de vendas a partir de um arquivo CSV em disco."""
        caminho_arquivo = Path(caminho)
        with caminho_arquivo.open(mode="r", encoding=encoding, newline="") as arquivo:
            return self._processar_fluxo(
                arquivo,
                delimitador=delimitador,
                limpar_anteriores=limpar_anteriores,
            )

    def carregar_texto(
        self,
        conteudo_csv: str,
        delimitador: str = ",",
        limpar_anteriores: bool = False,
    ) -> ResultadoLeitura:
        """Carrega registros de vendas a partir de conteúdo CSV em memória."""
        fluxo = io.StringIO(conteudo_csv, newline="")
        return self._processar_fluxo(
            fluxo,
            delimitador=delimitador,
            limpar_anteriores=limpar_anteriores,
        )

    def filtrar_vendas(self, filtro: FiltroVendas | None = None) -> list[RegistroVenda]:
        """Filtra os registros válidos segundo período, categoria, região e status."""
        filtro_ativo = filtro or FiltroVendas()
        inicio, fim = self._normalizar_intervalo(filtro_ativo)
        categoria = self._normalizar_filtro_texto(filtro_ativo.categoria)
        regiao = self._normalizar_filtro_texto(filtro_ativo.regiao)
        status_permitidos = self._normalizar_filtro_status(filtro_ativo.status)

        selecionados: list[RegistroVenda] = []
        for registro in self._registros:
            if inicio is not None and registro.data_hora < inicio:
                continue
            if fim is not None and registro.data_hora > fim:
                continue
            if categoria is not None and registro.categoria.casefold() != categoria:
                continue
            if regiao is not None and registro.regiao.casefold() != regiao:
                continue
            if status_permitidos is not None and registro.status not in status_permitidos:
                continue
            selecionados.append(registro)
        return selecionados

    def calcular_metricas(
        self, registros: list[RegistroVenda] | None = None
    ) -> MetricasGerais:
        """Calcula receita total, quantidade vendida, transações e ticket médio."""
        base = self._registros if registros is None else registros
        transacoes = len(base)
        if transacoes == 0:
            return MetricasGerais(
                receita_total=0.0,
                quantidade_total=0,
                transacoes_validas=0,
                ticket_medio=0.0,
            )

        receita_bruta = sum(registro.valor_total for registro in base)
        quantidade_total = sum(registro.quantidade for registro in base)
        receita_total = round(receita_bruta, 2)
        ticket_medio = round(receita_bruta / transacoes, 2)
        return MetricasGerais(
            receita_total=receita_total,
            quantidade_total=quantidade_total,
            transacoes_validas=transacoes,
            ticket_medio=ticket_medio,
        )

    def agregar_por_categoria(
        self, registros: list[RegistroVenda] | None = None
    ) -> dict[str, AgregacaoSegmento]:
        """Agrega receita, quantidade vendida e transações por categoria."""
        base = self._registros if registros is None else registros
        return self._agregar_por_atributo(base, lambda r: r.categoria)

    def agregar_por_regiao(
        self, registros: list[RegistroVenda] | None = None
    ) -> dict[str, AgregacaoSegmento]:
        """Agrega receita, quantidade vendida e transações por região."""
        base = self._registros if registros is None else registros
        return self._agregar_por_atributo(base, lambda r: r.regiao)

    def gerar_ranking_produtos(
        self,
        registros: list[RegistroVenda] | None = None,
        top_n: int = 5,
        criterio: CriterioRanking = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Gera o ranking top-N de produtos por receita ou quantidade vendida."""
        if top_n <= 0:
            raise ValueError("O parâmetro 'top_n' deve ser maior que zero.")
        if not isinstance(criterio, CriterioRanking):
            raise ValueError("Critério de ranking inválido.")

        base = self._registros if registros is None else registros
        agregado = self._agregar_por_atributo(base, lambda r: r.produto)

        def _chave_ordenacao(
            item: tuple[str, AgregacaoSegmento],
        ) -> tuple[float, float, str]:
            produto, dados = item
            if criterio == CriterioRanking.RECEITA:
                return (-dados.receita, -dados.quantidade, produto.casefold())
            return (-dados.quantidade, -dados.receita, produto.casefold())

        ordenado = sorted(agregado.items(), key=_chave_ordenacao)[:top_n]
        return [
            ItemRankingProduto(
                posicao=posicao,
                produto=produto,
                quantidade=dados.quantidade,
                receita=dados.receita,
            )
            for posicao, (produto, dados) in enumerate(ordenado, start=1)
        ]

    def gerar_relatorio(
        self,
        filtro: FiltroVendas | None = None,
        top_n: int = 5,
    ) -> RelatorioVendas:
        """Produz o relatório estruturado completo para o período e critérios dados."""
        if top_n <= 0:
            raise ValueError("O parâmetro 'top_n' deve ser maior que zero.")

        filtro_ativo = filtro or FiltroVendas()
        inicio, fim = self._normalizar_intervalo(filtro_ativo)
        filtrados = self.filtrar_vendas(filtro_ativo)
        status_permitidos = self._normalizar_filtro_status(filtro_ativo.status)

        periodo = PeriodoAnalisado(
            data_inicio=inicio,
            data_fim=fim,
            primeira_venda=min((r.data_hora for r in filtrados), default=None),
            ultima_venda=max((r.data_hora for r in filtrados), default=None),
            categoria_filtrada=(
                filtro_ativo.categoria.strip()
                if filtro_ativo.categoria and filtro_ativo.categoria.strip()
                else None
            ),
            regiao_filtrada=(
                filtro_ativo.regiao.strip()
                if filtro_ativo.regiao and filtro_ativo.regiao.strip()
                else None
            ),
            status_filtrado=(
                tuple(sorted(s.value for s in status_permitidos))
                if status_permitidos is not None
                else None
            ),
        )

        qualidade = QualidadeDados(
            linhas_processadas=self.total_linhas_processadas,
            linhas_validas=len(self._registros),
            linhas_invalidas=len(self._erros),
            erros=list(self._erros),
        )

        return RelatorioVendas(
            periodo=periodo,
            metricas_gerais=self.calcular_metricas(filtrados),
            por_categoria=self.agregar_por_categoria(filtrados),
            por_regiao=self.agregar_por_regiao(filtrados),
            ranking_produtos_receita=self.gerar_ranking_produtos(
                filtrados, top_n=top_n, criterio=CriterioRanking.RECEITA
            ),
            ranking_produtos_quantidade=self.gerar_ranking_produtos(
                filtrados, top_n=top_n, criterio=CriterioRanking.QUANTIDADE
            ),
            qualidade_dados=qualidade,
        )

    def _resolver_mapeamento_colunas(
        self, mapeamento_colunas: dict[str, str] | None
    ) -> dict[str, str]:
        """Mescla o mapeamento padrão com eventuais nomes customizados de colunas."""
        mapeamento = {coluna: coluna for coluna in COLUNAS_PADRAO}
        if mapeamento_colunas is None:
            return mapeamento

        for campo, nome_coluna in mapeamento_colunas.items():
            if campo not in mapeamento:
                raise ValueError(f"Campo desconhecido no mapeamento: '{campo}'.")
            nome_limpo = nome_coluna.strip()
            if not nome_limpo:
                raise ValueError(f"Nome de coluna inválido para '{campo}'.")
            mapeamento[campo] = nome_limpo
        return mapeamento

    def _processar_fluxo(
        self,
        fluxo: io.TextIOBase,
        delimitador: str,
        limpar_anteriores: bool,
    ) -> ResultadoLeitura:
        """Lê cabeçalho e linhas de um fluxo CSV validando cada registro."""
        if not delimitador or len(delimitador) != 1:
            raise ValueError("O delimitador CSV deve ser um único caractere.")

        if limpar_anteriores:
            self.limpar()

        leitor = csv.reader(fluxo, delimiter=delimitador)
        cabecalho = self._ler_cabecalho(leitor)
        indice_colunas = self._indexar_cabecalho(cabecalho)
        total_colunas_cabecalho = len(cabecalho)

        validos_lote: list[RegistroVenda] = []
        erros_lote: list[ErroRegistro] = []

        while True:
            try:
                linha = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                erros_lote.append(
                    ErroRegistro(
                        linha=max(1, leitor.line_num),
                        dados_brutos="",
                        motivo=f"Erro de sintaxe CSV: {exc}",
                    )
                )
                continue

            if not linha:
                continue

            numero_linha = leitor.line_num
            dados_brutos = self._formatar_linha_bruta(linha, delimitador)

            try:
                registro = self._validar_e_converter_linha(
                    linha,
                    indice_colunas,
                    total_colunas_cabecalho,
                )
                validos_lote.append(registro)
            except ValueError as exc:
                erros_lote.append(
                    ErroRegistro(
                        linha=numero_linha,
                        dados_brutos=dados_brutos,
                        motivo=str(exc),
                    )
                )

        self._registros.extend(validos_lote)
        self._erros.extend(erros_lote)

        return ResultadoLeitura(
            linhas_processadas=len(validos_lote) + len(erros_lote),
            linhas_validas=len(validos_lote),
            linhas_invalidas=len(erros_lote),
            erros=tuple(erros_lote),
        )

    def _ler_cabecalho(self, leitor: Any) -> list[str]:
        """Localiza a primeira linha não vazia para usar como cabeçalho CSV."""
        while True:
            try:
                linha = next(leitor)
            except StopIteration as exc:
                raise CabecalhoCSVError(
                    "Conteúdo CSV vazio: cabeçalho não encontrado."
                ) from exc
            except csv.Error as exc:
                raise CabecalhoCSVError(f"Erro ao ler cabeçalho CSV: {exc}") from exc

            if linha:
                return linha

    def _indexar_cabecalho(self, cabecalho: list[str]) -> dict[str, int]:
        """Valida presença e unicidade das colunas obrigatórias no cabeçalho."""
        colunas_encontradas: dict[str, int] = {}
        duplicadas: set[str] = set()

        for indice, nome_bruto in enumerate(cabecalho):
            nome_limpo = _normalizar_nome_coluna(nome_bruto.lstrip("\ufeff"))
            if not nome_limpo:
                continue
            if nome_limpo in colunas_encontradas:
                duplicadas.add(nome_limpo)
            else:
                colunas_encontradas[nome_limpo] = indice

        indices: dict[str, int] = {}
        ausentes: list[str] = []
        colunas_duplicadas_obrigatorias: list[str] = []

        for campo, nome_esperado in self._mapeamento_colunas.items():
            nome_norm = _normalizar_nome_coluna(nome_esperado)
            if nome_norm in duplicadas:
                colunas_duplicadas_obrigatorias.append(nome_esperado)
            elif nome_norm not in colunas_encontradas:
                ausentes.append(nome_esperado)
            else:
                indices[campo] = colunas_encontradas[nome_norm]

        if colunas_duplicadas_obrigatorias:
            raise CabecalhoCSVError(
                "Colunas duplicadas no cabeçalho: "
                f"{', '.join(colunas_duplicadas_obrigatorias)}."
            )
        if ausentes:
            raise CabecalhoCSVError(
                f"Colunas obrigatórias ausentes no cabeçalho: {', '.join(ausentes)}."
            )
        return indices

    def _formatar_linha_bruta(self, linha: list[str], delimitador: str) -> str:
        """Reconstrói a representação textual CSV da linha analisada."""
        buffer = io.StringIO()
        escritor = csv.writer(buffer, delimiter=delimitador, lineterminator="")
        escritor.writerow(linha)
        return buffer.getvalue()

    def _validar_e_converter_linha(
        self,
        linha: list[str],
        indice_colunas: dict[str, int],
        total_colunas_cabecalho: int,
    ) -> RegistroVenda:
        """Valida estrutura e tipos dos campos de uma linha do CSV."""
        if len(linha) != total_colunas_cabecalho:
            raise ValueError(
                "Quantidade de colunas inválida: "
                f"esperado {total_colunas_cabecalho}, encontrado {len(linha)}."
            )

        valores_brutos = {
            campo: linha[indice].strip() for campo, indice in indice_colunas.items()
        }
        erros_campo: list[str] = []

        for campo, valor in valores_brutos.items():
            if not valor:
                nome_coluna = self._mapeamento_colunas[campo]
                erros_campo.append(f"Campo obrigatório '{nome_coluna}' está vazio.")

        data_hora: datetime | None = None
        if valores_brutos["data_hora"]:
            try:
                data_hora = self._converter_data_hora(valores_brutos["data_hora"])
            except ValueError as exc:
                erros_campo.append(str(exc))

        quantidade: int | None = None
        if valores_brutos["quantidade"]:
            try:
                quantidade = self._converter_inteiro_positivo(
                    valores_brutos["quantidade"]
                )
            except ValueError as exc:
                erros_campo.append(str(exc))

        preco_unitario: float | None = None
        if valores_brutos["preco_unitario"]:
            try:
                preco_unitario = self._converter_float_positivo(
                    valores_brutos["preco_unitario"]
                )
            except ValueError as exc:
                erros_campo.append(str(exc))

        status: StatusVenda | None = None
        if valores_brutos["status"]:
            try:
                status = StatusVenda.converter(valores_brutos["status"])
            except ValueError as exc:
                erros_campo.append(str(exc))

        if erros_campo:
            raise ValueError("; ".join(erros_campo))

        assert data_hora is not None
        assert quantidade is not None
        assert preco_unitario is not None
        assert status is not None

        return RegistroVenda(
            id_transacao=valores_brutos["id_transacao"],
            data_hora=data_hora,
            produto=valores_brutos["produto"],
            categoria=valores_brutos["categoria"],
            quantidade=quantidade,
            preco_unitario=preco_unitario,
            regiao=valores_brutos["regiao"],
            status=status,
        )

    def _converter_data_hora(self, texto: str) -> datetime:
        """Converte texto de data/hora nos formatos comuns ou ISO 8601."""
        texto_limpo = texto.strip()
        for formato in FORMATOS_DATA_HORA:
            try:
                return datetime.strptime(texto_limpo, formato)
            except ValueError:
                continue

        iso_normalizado = (
            texto_limpo[:-1] + "+00:00" if texto_limpo.endswith("Z") else texto_limpo
        )
        try:
            dt = datetime.fromisoformat(iso_normalizado)
        except ValueError as exc:
            raise ValueError(f"Data/hora inválida: '{texto}'.") from exc

        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt

    def _converter_inteiro_positivo(self, texto: str) -> int:
        """Converte texto para inteiro estritamente positivo."""
        texto_limpo = texto.strip()
        if "_" in texto_limpo:
            raise ValueError(f"Quantidade inválida (não inteira): '{texto}'.")
        try:
            valor = int(texto_limpo)
        except ValueError as exc:
            raise ValueError(
                f"Quantidade inválida (não inteira): '{texto}'."
            ) from exc

        if valor <= 0:
            raise ValueError(f"Quantidade deve ser maior que zero: {valor}.")
        return valor

    def _converter_float_positivo(self, texto: str) -> float:
        """Converte texto para ponto flutuante finito e estritamente positivo."""
        texto_limpo = texto.strip()
        if "_" in texto_limpo:
            raise ValueError(f"Preço unitário inválido: '{texto}'.")
        if "," in texto_limpo and "." not in texto_limpo and texto_limpo.count(",") == 1:
            texto_limpo = texto_limpo.replace(",", ".")

        try:
            valor = float(texto_limpo)
        except ValueError as exc:
            raise ValueError(f"Preço unitário inválido: '{texto}'.") from exc

        if not math.isfinite(valor):
            raise ValueError(f"Preço unitário não finito: '{texto}'.")
        if valor <= 0:
            raise ValueError(f"Preço unitário deve ser maior que zero: {valor}.")
        return valor

    def _normalizar_intervalo(
        self, filtro: FiltroVendas
    ) -> tuple[datetime | None, datetime | None]:
        """Normaliza e valida as datas de início e fim de um filtro."""
        inicio = (
            self._normalizar_limite_data(filtro.data_inicio, fim_do_dia=False)
            if filtro.data_inicio is not None
            else None
        )
        fim = (
            self._normalizar_limite_data(filtro.data_fim, fim_do_dia=True)
            if filtro.data_fim is not None
            else None
        )
        if inicio is not None and fim is not None and inicio > fim:
            raise ValueError("A data de início não pode ser posterior à data de fim.")
        return inicio, fim

    def _normalizar_limite_data(
        self, valor: datetime | date, fim_do_dia: bool
    ) -> datetime:
        """Converte date ou datetime para datetime naive comparável."""
        if isinstance(valor, datetime):
            if valor.tzinfo is not None:
                return valor.astimezone(timezone.utc).replace(tzinfo=None)
            return valor
        if fim_do_dia:
            return datetime(valor.year, valor.month, valor.day, 23, 59, 59, 999999)
        return datetime(valor.year, valor.month, valor.day, 0, 0, 0)

    def _normalizar_filtro_texto(self, texto: str | None) -> str | None:
        """Normaliza strings de filtro para comparação case-insensitive."""
        if texto is None:
            return None
        limpo = texto.strip()
        return limpo.casefold() if limpo else None

    def _normalizar_filtro_status(
        self, status: StatusVenda | set[StatusVenda] | None
    ) -> set[StatusVenda] | None:
        """Converte filtro de status único ou conjunto para set."""
        if status is None:
            return None
        if isinstance(status, StatusVenda):
            return {status}
        return set(status)

    def _agregar_por_atributo(
        self,
        registros: list[RegistroVenda],
        extrator_chave: Callable[[RegistroVenda], str],
    ) -> dict[str, AgregacaoSegmento]:
        """Agrupa receita, quantidade vendida e transações por chave extraída."""
        receitas: dict[str, float] = {}
        quantidades: dict[str, int] = {}
        transacoes: dict[str, int] = {}

        for registro in registros:
            chave = extrator_chave(registro)
            receitas[chave] = receitas.get(chave, 0.0) + registro.valor_total
            quantidades[chave] = quantidades.get(chave, 0) + registro.quantidade
            transacoes[chave] = transacoes.get(chave, 0) + 1

        chaves_ordenadas = sorted(
            receitas.keys(),
            key=lambda c: (-receitas[c], -quantidades[c], c.casefold()),
        )
        return {
            chave: AgregacaoSegmento(
                receita=round(receitas[chave], 2),
                quantidade=quantidades[chave],
                transacoes=transacoes[chave],
            )
            for chave in chaves_ordenadas
        }
