"""Sistema de análise de logs e registros de vendas em formato CSV."""

from collections.abc import Callable, Iterable
import csv
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from enum import Enum
import io
import json
import math
from pathlib import Path
from typing import Any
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

ALIASES_COLUNAS: dict[str, str] = {
    "id": "id_transacao",
    "transacao_id": "id_transacao",
    "data": "data_hora",
    "data/hora": "data_hora",
    "datahora": "data_hora",
    "preco": "preco_unitario",
    "valor_unitario": "preco_unitario",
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


def _normalizar_texto_limpo(texto: str) -> str:
    """Remove espaços nas extremidades e colapsa espaços internos."""
    return " ".join(texto.split())


def _normalizar_texto_comparacao(texto: str) -> str:
    """Normaliza texto removendo acentos, espaços extras e maiúsculas."""
    sem_espacos = _normalizar_texto_limpo(texto)
    decomposicao = unicodedata.normalize("NFKD", sem_espacos)
    sem_acentos = "".join(
        caractere for caractere in decomposicao if not unicodedata.combining(caractere)
    )
    return sem_acentos.casefold()


def _normalizar_limite_data(
    valor: datetime | date | None,
    *,
    fim_do_dia: bool,
) -> datetime | None:
    """Converte date ou datetime para datetime naive comparável."""
    if valor is None:
        return None
    if isinstance(valor, datetime):
        if valor.tzinfo is not None:
            return valor.astimezone(timezone.utc).replace(tzinfo=None)
        return valor
    horario = time.max if fim_do_dia else time.min
    return datetime.combine(valor, horario)


class StatusVenda(Enum):
    """Status possíveis para uma transação de venda."""

    CONCLUIDA = "concluida"
    PENDENTE = "pendente"
    CANCELADA = "cancelada"
    ESTORNADA = "estornada"

    @classmethod
    def interpretar(cls, valor: "StatusVenda | str") -> "StatusVenda":
        """Converte uma string ou enum para um StatusVenda válido."""
        if isinstance(valor, cls):
            return valor
        texto = valor.strip()
        if not texto:
            raise ValueError("Campo obrigatório vazio: status.")
        normalizado = _normalizar_texto_comparacao(texto)
        for status in cls:
            if status.value == normalizado:
                return status
        raise ValueError(f"Status de venda desconhecido: {texto!r}.")


class CriterioRanking(Enum):
    """Critérios de ordenação para o ranking de produtos."""

    RECEITA = "receita"
    QUANTIDADE = "quantidade"


class ErroAnalisadorVendas(Exception):
    """Exceção base para erros de processamento do analisador de vendas."""


class CabecalhoInvalidoError(ErroAnalisadorVendas):
    """Lançada quando o cabeçalho CSV está ausente ou não possui as colunas esperadas."""


@dataclass(frozen=True)
class ErroLinhaCSV:
    """Registro de falha ocorrida na leitura ou validação de uma linha CSV."""

    numero_linha: int
    dados_brutos: str
    motivo: str

    def para_dict(self) -> dict[str, Any]:
        """Converte o erro de linha para dicionário serializável."""
        return {
            "numero_linha": self.numero_linha,
            "dados_brutos": self.dados_brutos,
            "motivo": self.motivo,
        }


@dataclass(frozen=True)
class ResumoCarga:
    """Sumário da qualidade dos dados processados na leitura CSV."""

    linhas_processadas: int
    linhas_validas: int
    linhas_invalidas: int
    erros: tuple[ErroLinhaCSV, ...]

    @property
    def taxa_sucesso_pct(self) -> float:
        """Percentual de linhas válidas sobre o total processado."""
        if self.linhas_processadas == 0:
            return 0.0
        return round((self.linhas_validas / self.linhas_processadas) * 100.0, 2)

    def para_dict(self) -> dict[str, Any]:
        """Converte o sumário de qualidade para dicionário serializável."""
        return {
            "linhas_processadas": self.linhas_processadas,
            "linhas_validas": self.linhas_validas,
            "linhas_invalidas": self.linhas_invalidas,
            "taxa_sucesso_pct": self.taxa_sucesso_pct,
            "erros": [erro.para_dict() for erro in self.erros],
        }


@dataclass(frozen=True)
class RegistroVenda:
    """Representa um registro válido de transação de venda."""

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

    data_inicio: datetime | date | None = None
    data_fim: datetime | date | None = None
    categoria: str | None = None
    regiao: str | None = None
    status: StatusVenda | str | None = None


@dataclass(frozen=True)
class MetricasGerais:
    """Métricas consolidadas calculadas sobre um conjunto de vendas."""

    receita_total: float
    quantidade_total_itens: int
    transacoes_validas: int
    ticket_medio: float

    def para_dict(self) -> dict[str, Any]:
        """Converte as métricas gerais para dicionário serializável."""
        return {
            "receita_total": self.receita_total,
            "quantidade_total_itens": self.quantidade_total_itens,
            "transacoes_validas": self.transacoes_validas,
            "ticket_medio": self.ticket_medio,
        }


@dataclass(frozen=True)
class MetricasGrupo:
    """Métricas agregadas por categoria ou região."""

    nome: str
    receita: float
    quantidade: int
    transacoes: int

    def para_dict(self) -> dict[str, Any]:
        """Converte as métricas do grupo para dicionário serializável."""
        return {
            "nome": self.nome,
            "receita": self.receita,
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class ItemRankingProduto:
    """Representa uma posição no ranking dos produtos mais vendidos."""

    posicao: int
    produto: str
    receita: float
    quantidade: int
    transacoes: int

    def para_dict(self) -> dict[str, Any]:
        """Converte o item de ranking para dicionário serializável."""
        return {
            "posicao": self.posicao,
            "produto": self.produto,
            "receita": self.receita,
            "quantidade": self.quantidade,
            "transacoes": self.transacoes,
        }


@dataclass(frozen=True)
class PeriodoAnalisado:
    """Informações sobre o recorte temporal e filtros aplicados ao relatório."""

    data_inicio_filtro: datetime | None
    data_fim_filtro: datetime | None
    primeira_venda: datetime | None
    ultima_venda: datetime | None
    categoria_filtro: str | None = None
    regiao_filtro: str | None = None
    status_filtro: StatusVenda | None = None

    def para_dict(self) -> dict[str, Any]:
        """Converte o período analisado para dicionário serializável."""
        return {
            "data_inicio_filtro": (
                self.data_inicio_filtro.isoformat()
                if self.data_inicio_filtro is not None
                else None
            ),
            "data_fim_filtro": (
                self.data_fim_filtro.isoformat()
                if self.data_fim_filtro is not None
                else None
            ),
            "primeira_venda": (
                self.primeira_venda.isoformat()
                if self.primeira_venda is not None
                else None
            ),
            "ultima_venda": (
                self.ultima_venda.isoformat()
                if self.ultima_venda is not None
                else None
            ),
            "filtros": {
                "categoria": self.categoria_filtro,
                "regiao": self.regiao_filtro,
                "status": (
                    self.status_filtro.value
                    if self.status_filtro is not None
                    else None
                ),
            },
        }


@dataclass(frozen=True)
class RelatorioVendas:
    """Relatório estruturado com métricas, rankings e qualidade dos dados."""

    periodo: PeriodoAnalisado
    metricas_gerais: MetricasGerais
    por_categoria: tuple[MetricasGrupo, ...]
    por_regiao: tuple[MetricasGrupo, ...]
    ranking_por_receita: tuple[ItemRankingProduto, ...]
    ranking_por_quantidade: tuple[ItemRankingProduto, ...]
    qualidade_dados: ResumoCarga

    def para_dict(self) -> dict[str, Any]:
        """Converte o relatório completo para dicionário compatível com JSON."""
        return {
            "periodo": self.periodo.para_dict(),
            "metricas_gerais": self.metricas_gerais.para_dict(),
            "por_categoria": {
                grupo.nome: {
                    "receita": grupo.receita,
                    "quantidade": grupo.quantidade,
                    "transacoes": grupo.transacoes,
                }
                for grupo in self.por_categoria
            },
            "por_regiao": {
                grupo.nome: {
                    "receita": grupo.receita,
                    "quantidade": grupo.quantidade,
                    "transacoes": grupo.transacoes,
                }
                for grupo in self.por_regiao
            },
            "ranking_produtos": {
                "por_receita": [
                    item.para_dict() for item in self.ranking_por_receita
                ],
                "por_quantidade": [
                    item.para_dict() for item in self.ranking_por_quantidade
                ],
            },
            "qualidade_dados": self.qualidade_dados.para_dict(),
        }

    def para_json(self, indent: int = 2) -> str:
        """Serializa o relatório estruturado em formato JSON."""
        return json.dumps(self.para_dict(), ensure_ascii=False, indent=indent)

    def para_texto(self) -> str:
        """Gera uma representação textual legível do relatório completo."""
        linhas = [
            "=== RELATÓRIO DE ANÁLISE DE VENDAS ===",
            "",
            "[Período Analisado]",
            f"Início do filtro: {self._formatar_data(self.periodo.data_inicio_filtro, 'Não definido')}",
            f"Fim do filtro: {self._formatar_data(self.periodo.data_fim_filtro, 'Não definido')}",
            f"Primeira venda: {self._formatar_data(self.periodo.primeira_venda, 'N/A')}",
            f"Última venda: {self._formatar_data(self.periodo.ultima_venda, 'N/A')}",
            (
                "Critérios adicionais: "
                f"categoria={self.periodo.categoria_filtro or 'Todas'} | "
                f"região={self.periodo.regiao_filtro or 'Todas'} | "
                f"status={self.periodo.status_filtro.value if self.periodo.status_filtro else 'Todos'}"
            ),
            "",
            "[Métricas Gerais]",
            f"Transações válidas: {self.metricas_gerais.transacoes_validas}",
            f"Quantidade total de itens: {self.metricas_gerais.quantidade_total_itens}",
            f"Receita total: R$ {self.metricas_gerais.receita_total:.2f}",
            f"Ticket médio: R$ {self.metricas_gerais.ticket_medio:.2f}",
            "",
        ]

        linhas.extend(
            self._formatar_grupos("Detalhamento por Categoria", self.por_categoria)
        )
        linhas.append("")
        linhas.extend(
            self._formatar_grupos("Detalhamento por Região", self.por_regiao)
        )
        linhas.append("")
        linhas.extend(
            self._formatar_ranking(
                "Ranking de Produtos - Por Receita", self.ranking_por_receita
            )
        )
        linhas.append("")
        linhas.extend(
            self._formatar_ranking(
                "Ranking de Produtos - Por Quantidade", self.ranking_por_quantidade
            )
        )
        linhas.extend(
            [
                "",
                "[Qualidade dos Dados]",
                f"Linhas processadas: {self.qualidade_dados.linhas_processadas}",
                f"Linhas válidas: {self.qualidade_dados.linhas_validas}",
                f"Linhas inválidas: {self.qualidade_dados.linhas_invalidas}",
                f"Taxa de sucesso: {self.qualidade_dados.taxa_sucesso_pct:.2f}%",
            ]
        )

        if not self.qualidade_dados.erros:
            linhas.append("Erros registrados: Nenhum erro encontrado.")
        else:
            linhas.append("Erros registrados:")
            for erro in self.qualidade_dados.erros:
                linhas.append(
                    f"  - Linha {erro.numero_linha}: {erro.motivo} | "
                    f"Dados brutos: {erro.dados_brutos!r}"
                )

        return "\n".join(linhas)

    def __str__(self) -> str:
        return self.para_texto()

    def _formatar_data(self, valor: datetime | None, padrao: str) -> str:
        """Formata datas opcionais para exibição textual."""
        return valor.isoformat(sep=" ") if valor is not None else padrao

    def _formatar_grupos(
        self,
        titulo: str,
        grupos: tuple[MetricasGrupo, ...],
    ) -> list[str]:
        """Formata seções de agrupamento por categoria ou região."""
        secao = [f"[{titulo}]"]
        if not grupos:
            secao.append("Nenhum registro encontrado.")
            return secao
        for grupo in grupos:
            secao.append(
                f"- {grupo.nome}: receita R$ {grupo.receita:.2f} | "
                f"quantidade: {grupo.quantidade} | transações: {grupo.transacoes}"
            )
        return secao

    def _formatar_ranking(
        self,
        titulo: str,
        itens: tuple[ItemRankingProduto, ...],
    ) -> list[str]:
        """Formata seções de ranking de produtos."""
        secao = [f"[{titulo}]"]
        if not itens:
            secao.append("Nenhum registro encontrado.")
            return secao
        for item in itens:
            secao.append(
                f"{item.posicao}. {item.produto}: receita R$ {item.receita:.2f} | "
                f"quantidade: {item.quantidade} | transações: {item.transacoes}"
            )
        return secao


class _RastreadorLinhas:
    """Iterador auxiliar que preserva número de linha e texto bruto para csv.reader."""

    def __init__(self, stream: Iterable[str]) -> None:
        self._iter = iter(stream)
        self._buffer: list[str] = []
        self._ultimo_consumo: int = 0
        self.numero_linha_atual: int = 0

    def __iter__(self) -> "_RastreadorLinhas":
        return self

    def __next__(self) -> str:
        linha = next(self._iter)
        self.numero_linha_atual += 1
        self._buffer.append(linha.rstrip("\r\n"))
        return linha

    def consumir_bruto(self) -> tuple[int, str, bool]:
        """Retorna (linha_inicial, texto_bruto, houve_progresso) do registro atual."""
        qtd = len(self._buffer)
        progresso = self.numero_linha_atual > self._ultimo_consumo
        self._ultimo_consumo = self.numero_linha_atual
        if qtd == 0:
            return self.numero_linha_atual, "", progresso
        linha_inicial = self.numero_linha_atual - qtd + 1
        texto = "\n".join(self._buffer)
        self._buffer.clear()
        return linha_inicial, texto, progresso


class AnalisadorVendas:
    """Carrega, valida, filtra, agrega e gera relatórios sobre vendas em CSV."""

    def __init__(self) -> None:
        self._registros: list[RegistroVenda] = []
        self._erros: list[ErroLinhaCSV] = []

    @classmethod
    def de_arquivo(
        cls,
        caminho: str | Path,
        encoding: str = "utf-8",
        delimitador: str = ",",
    ) -> "AnalisadorVendas":
        """Cria um analisador já carregado a partir de um arquivo CSV."""
        analisador = cls()
        analisador.carregar_arquivo(
            caminho=caminho,
            encoding=encoding,
            delimitador=delimitador,
        )
        return analisador

    @classmethod
    def de_texto(
        cls,
        conteudo: str,
        delimitador: str = ",",
    ) -> "AnalisadorVendas":
        """Cria um analisador já carregado a partir de texto CSV em memória."""
        analisador = cls()
        analisador.carregar_texto(conteudo=conteudo, delimitador=delimitador)
        return analisador

    @property
    def registros(self) -> tuple[RegistroVenda, ...]:
        """Retorna os registros válidos atualmente carregados."""
        return tuple(self._registros)

    @property
    def erros(self) -> tuple[ErroLinhaCSV, ...]:
        """Retorna os erros de leitura e validação registrados."""
        return tuple(self._erros)

    def limpar(self) -> None:
        """Remove todos os registros válidos e erros armazenados."""
        self._registros.clear()
        self._erros.clear()

    def carregar_arquivo(
        self,
        caminho: str | Path,
        encoding: str = "utf-8",
        delimitador: str = ",",
        *,
        acumular: bool = False,
    ) -> ResumoCarga:
        """Carrega e valida registros de vendas de um arquivo CSV em disco."""
        with Path(caminho).open("r", encoding=encoding, newline="") as arquivo:
            return self._carregar_stream(
                arquivo,
                delimitador=delimitador,
                acumular=acumular,
            )

    def carregar_texto(
        self,
        conteudo: str,
        delimitador: str = ",",
        *,
        acumular: bool = False,
    ) -> ResumoCarga:
        """Carrega e valida registros de vendas de conteúdo CSV em memória."""
        with io.StringIO(conteudo, newline="") as stream:
            return self._carregar_stream(
                stream,
                delimitador=delimitador,
                acumular=acumular,
            )

    def filtrar(self, filtro: FiltroVendas | None = None) -> list[RegistroVenda]:
        """Filtra os registros válidos por período, categoria, região e status."""
        criterios = filtro if filtro is not None else FiltroVendas()
        inicio, fim, categoria_norm, regiao_norm, status_norm = (
            self._normalizar_filtro(criterios)
        )

        resultado: list[RegistroVenda] = []
        for registro in self._registros:
            if inicio is not None and registro.data_hora < inicio:
                continue
            if fim is not None and registro.data_hora > fim:
                continue
            if (
                categoria_norm is not None
                and _normalizar_texto_comparacao(registro.categoria) != categoria_norm
            ):
                continue
            if (
                regiao_norm is not None
                and _normalizar_texto_comparacao(registro.regiao) != regiao_norm
            ):
                continue
            if status_norm is not None and registro.status != status_norm:
                continue
            resultado.append(registro)
        return resultado

    def calcular_metricas(
        self,
        registros: Iterable[RegistroVenda] | None = None,
    ) -> MetricasGerais:
        """Calcula receita total, quantidade, transações válidas e ticket médio."""
        alvo = self._resolver_alvo(registros)
        receita_bruta = 0.0
        quantidade_total = 0

        for registro in alvo:
            receita_bruta += registro.valor_total
            quantidade_total += registro.quantidade

        transacoes = len(alvo)
        receita_total = round(receita_bruta, 2)
        ticket_medio = round(receita_total / transacoes, 2) if transacoes > 0 else 0.0

        return MetricasGerais(
            receita_total=receita_total,
            quantidade_total_itens=quantidade_total,
            transacoes_validas=transacoes,
            ticket_medio=ticket_medio,
        )

    def agregar_por_categoria(
        self,
        registros: Iterable[RegistroVenda] | None = None,
    ) -> list[MetricasGrupo]:
        """Agrega receita, quantidade e transações por categoria."""
        return self._agregar_grupos(registros, lambda registro: registro.categoria)

    def agregar_por_regiao(
        self,
        registros: Iterable[RegistroVenda] | None = None,
    ) -> list[MetricasGrupo]:
        """Agrega receita, quantidade e transações por região."""
        return self._agregar_grupos(registros, lambda registro: registro.regiao)

    def ranking_produtos(
        self,
        registros: Iterable[RegistroVenda] | None = None,
        *,
        top_n: int = 5,
        criterio: CriterioRanking = CriterioRanking.RECEITA,
    ) -> list[ItemRankingProduto]:
        """Gera o ranking dos top-N produtos por receita ou quantidade vendida."""
        if top_n <= 0:
            raise ValueError("O parâmetro top_n deve ser positivo.")

        grupos = self._agregar_grupos(registros, lambda registro: registro.produto)
        if criterio == CriterioRanking.RECEITA:
            ordenados = sorted(
                grupos,
                key=lambda item: (-item.receita, -item.quantidade, item.nome.casefold()),
            )
        else:
            ordenados = sorted(
                grupos,
                key=lambda item: (-item.quantidade, -item.receita, item.nome.casefold()),
            )

        return [
            ItemRankingProduto(
                posicao=posicao,
                produto=grupo.nome,
                receita=grupo.receita,
                quantidade=grupo.quantidade,
                transacoes=grupo.transacoes,
            )
            for posicao, grupo in enumerate(ordenados[:top_n], start=1)
        ]

    def resumo_qualidade(self) -> ResumoCarga:
        """Retorna o sumário acumulado da qualidade dos dados carregados."""
        validas = len(self._registros)
        invalidas = len(self._erros)
        return ResumoCarga(
            linhas_processadas=validas + invalidas,
            linhas_validas=validas,
            linhas_invalidas=invalidas,
            erros=tuple(self._erros),
        )

    def gerar_relatorio(
        self,
        filtro: FiltroVendas | None = None,
        top_n: int = 5,
    ) -> RelatorioVendas:
        """Gera o relatório completo consolidando filtro, métricas, rankings e erros."""
        if top_n <= 0:
            raise ValueError("O parâmetro top_n deve ser positivo.")

        criterios = filtro if filtro is not None else FiltroVendas()
        inicio, fim, _, _, status_norm = self._normalizar_filtro(criterios)
        filtrados = self.filtrar(criterios)

        primeira_venda = min((r.data_hora for r in filtrados), default=None)
        ultima_venda = max((r.data_hora for r in filtrados), default=None)

        categoria_filtro = (
            _normalizar_texto_limpo(criterios.categoria)
            if criterios.categoria is not None and criterios.categoria.strip()
            else None
        )
        regiao_filtro = (
            _normalizar_texto_limpo(criterios.regiao)
            if criterios.regiao is not None and criterios.regiao.strip()
            else None
        )

        periodo = PeriodoAnalisado(
            data_inicio_filtro=inicio,
            data_fim_filtro=fim,
            primeira_venda=primeira_venda,
            ultima_venda=ultima_venda,
            categoria_filtro=categoria_filtro,
            regiao_filtro=regiao_filtro,
            status_filtro=status_norm,
        )

        return RelatorioVendas(
            periodo=periodo,
            metricas_gerais=self.calcular_metricas(filtrados),
            por_categoria=tuple(self.agregar_por_categoria(filtrados)),
            por_regiao=tuple(self.agregar_por_regiao(filtrados)),
            ranking_por_receita=tuple(
                self.ranking_produtos(
                    filtrados,
                    top_n=top_n,
                    criterio=CriterioRanking.RECEITA,
                )
            ),
            ranking_por_quantidade=tuple(
                self.ranking_produtos(
                    filtrados,
                    top_n=top_n,
                    criterio=CriterioRanking.QUANTIDADE,
                )
            ),
            qualidade_dados=self.resumo_qualidade(),
        )

    def _carregar_stream(
        self,
        stream: Iterable[str],
        *,
        delimitador: str,
        acumular: bool,
    ) -> ResumoCarga:
        """Lê linhas de um fluxo CSV, descartando entradas inválidas com rastreio."""
        if len(delimitador) != 1:
            raise ValueError("O delimitador CSV deve possuir exatamente um caractere.")

        rastreador = _RastreadorLinhas(stream)
        leitor = csv.reader(rastreador, delimiter=delimitador)

        try:
            cabecalho = next(leitor)
        except StopIteration:
            if not acumular:
                self.limpar()
            return ResumoCarga(
                linhas_processadas=0,
                linhas_validas=0,
                linhas_invalidas=0,
                erros=(),
            )
        except csv.Error as exc:
            raise CabecalhoInvalidoError(f"Erro ao ler cabeçalho CSV: {exc}") from exc

        rastreador.consumir_bruto()
        indices_colunas = self._mapear_cabecalho(cabecalho)
        total_colunas = len(cabecalho)

        novos_registros: list[RegistroVenda] = []
        novos_erros: list[ErroLinhaCSV] = []

        while True:
            try:
                linha = next(leitor)
            except StopIteration:
                break
            except csv.Error as exc:
                num_linha, texto_bruto, progresso = rastreador.consumir_bruto()
                novos_erros.append(
                    ErroLinhaCSV(
                        numero_linha=num_linha,
                        dados_brutos=texto_bruto,
                        motivo=f"Erro de sintaxe CSV: {exc}",
                    )
                )
                if not progresso:
                    break
                continue

            num_linha, texto_bruto, _ = rastreador.consumir_bruto()
            try:
                registro = self._converter_linha(linha, indices_colunas, total_colunas)
                novos_registros.append(registro)
            except ValueError as exc:
                novos_erros.append(
                    ErroLinhaCSV(
                        numero_linha=num_linha,
                        dados_brutos=texto_bruto,
                        motivo=str(exc),
                    )
                )

        if not acumular:
            self.limpar()

        self._registros.extend(novos_registros)
        self._erros.extend(novos_erros)

        return ResumoCarga(
            linhas_processadas=len(novos_registros) + len(novos_erros),
            linhas_validas=len(novos_registros),
            linhas_invalidas=len(novos_erros),
            erros=tuple(novos_erros),
        )

    def _mapear_cabecalho(self, cabecalho: list[str]) -> dict[str, int]:
        """Valida o cabeçalho e mapeia o índice de cada coluna obrigatória."""
        if not cabecalho or all(not col.strip() for col in cabecalho):
            raise CabecalhoInvalidoError("Cabeçalho CSV vazio ou ausente.")

        indices: dict[str, int] = {}
        for indice, nome_bruto in enumerate(cabecalho):
            nome_limpo = _normalizar_texto_comparacao(nome_bruto.lstrip("\ufeff"))
            nome_limpo = nome_limpo.replace(" ", "_")
            nome_canonico = ALIASES_COLUNAS.get(nome_limpo, nome_limpo)
            if nome_canonico in COLUNAS_OBRIGATORIAS:
                if nome_canonico in indices:
                    raise CabecalhoInvalidoError(
                        f"Coluna duplicada no cabeçalho: {nome_canonico!r}."
                    )
                indices[nome_canonico] = indice

        faltantes = [col for col in COLUNAS_OBRIGATORIAS if col not in indices]
        if faltantes:
            ausentes = ", ".join(faltantes)
            raise CabecalhoInvalidoError(
                f"Colunas obrigatórias ausentes no cabeçalho: {ausentes}."
            )

        return indices

    def _converter_linha(
        self,
        linha: list[str],
        indices_colunas: dict[str, int],
        total_colunas: int,
    ) -> RegistroVenda:
        """Valida uma linha de dados CSV e a converte em RegistroVenda."""
        if not linha:
            raise ValueError("Linha vazia.")
        if len(linha) < total_colunas:
            raise ValueError(
                f"Colunas faltantes: esperado {total_colunas}, encontrado {len(linha)}."
            )
        if len(linha) > total_colunas:
            raise ValueError(
                f"Colunas extras: esperado {total_colunas}, encontrado {len(linha)}."
            )

        valores = {campo: linha[idx] for campo, idx in indices_colunas.items()}

        id_transacao = self._validar_texto_obrigatorio(
            valores["id_transacao"], "id_transacao"
        )
        data_hora = self._interpretar_data_hora(valores["data_hora"])
        produto = self._validar_texto_obrigatorio(valores["produto"], "produto")
        categoria = self._validar_texto_obrigatorio(valores["categoria"], "categoria")
        quantidade = self._interpretar_quantidade(valores["quantidade"])
        preco_unitario = self._interpretar_preco(valores["preco_unitario"])
        regiao = self._validar_texto_obrigatorio(valores["regiao"], "regiao")
        status = StatusVenda.interpretar(valores["status"])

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

    def _validar_texto_obrigatorio(self, valor: str, nome_campo: str) -> str:
        """Garante que um campo textual obrigatório não esteja vazio."""
        texto = _normalizar_texto_limpo(valor)
        if not texto:
            raise ValueError(f"Campo obrigatório vazio: {nome_campo}.")
        return texto

    def _interpretar_data_hora(self, valor: str) -> datetime:
        """Converte string de data/hora para datetime naive."""
        texto = valor.strip()
        if not texto:
            raise ValueError("Campo obrigatório vazio: data_hora.")

        for formato in FORMATOS_DATA_HORA:
            try:
                return datetime.strptime(texto, formato)
            except ValueError:
                continue

        texto_iso = texto[:-1] + "+00:00" if texto.endswith(("Z", "z")) else texto
        try:
            dt = datetime.fromisoformat(texto_iso)
        except ValueError as exc:
            raise ValueError(f"Data/hora em formato inválido: {texto!r}.") from exc

        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt

    def _interpretar_quantidade(self, valor: str) -> int:
        """Converte e valida a quantidade inteira positiva de itens."""
        texto = valor.strip()
        if not texto:
            raise ValueError("Campo obrigatório vazio: quantidade.")
        try:
            quantidade = int(texto)
        except ValueError as exc:
            raise ValueError(f"Quantidade inválida: {texto!r}.") from exc
        if quantidade <= 0:
            raise ValueError(f"Quantidade deve ser maior que zero: {quantidade}.")
        return quantidade

    def _interpretar_preco(self, valor: str) -> float:
        """Converte e valida o preço unitário positivo e finito."""
        texto = valor.strip()
        if not texto:
            raise ValueError("Campo obrigatório vazio: preco_unitario.")
        if "," in texto and "." not in texto:
            texto = texto.replace(",", ".")
        try:
            preco = float(texto)
        except ValueError as exc:
            raise ValueError(f"Preço unitário inválido: {valor.strip()!r}.") from exc
        if not math.isfinite(preco) or preco <= 0.0:
            raise ValueError(f"Preço unitário deve ser maior que zero: {preco}.")
        return preco

    def _normalizar_filtro(
        self,
        filtro: FiltroVendas,
    ) -> tuple[
        datetime | None,
        datetime | None,
        str | None,
        str | None,
        StatusVenda | None,
    ]:
        """Valida e normaliza os critérios contidos em FiltroVendas."""
        inicio = _normalizar_limite_data(filtro.data_inicio, fim_do_dia=False)
        fim = _normalizar_limite_data(filtro.data_fim, fim_do_dia=True)

        if inicio is not None and fim is not None and inicio > fim:
            raise ValueError("data_inicio não pode ser posterior a data_fim.")

        categoria_norm = (
            _normalizar_texto_comparacao(filtro.categoria)
            if filtro.categoria is not None and filtro.categoria.strip()
            else None
        )
        regiao_norm = (
            _normalizar_texto_comparacao(filtro.regiao)
            if filtro.regiao is not None and filtro.regiao.strip()
            else None
        )

        if filtro.status is None or (
            isinstance(filtro.status, str) and not filtro.status.strip()
        ):
            status_norm = None
        else:
            status_norm = StatusVenda.interpretar(filtro.status)

        return inicio, fim, categoria_norm, regiao_norm, status_norm

    def _resolver_alvo(
        self,
        registros: Iterable[RegistroVenda] | None,
    ) -> list[RegistroVenda]:
        """Resolve a lista de registros alvo preservando listas vazias explícitas."""
        if registros is None:
            return self._registros
        return list(registros)

    def _agregar_grupos(
        self,
        registros: Iterable[RegistroVenda] | None,
        extrator_chave: Callable[[RegistroVenda], str],
    ) -> list[MetricasGrupo]:
        """Agrega receita, quantidade e transações por uma chave extraída do registro."""
        alvo = self._resolver_alvo(registros)
        acumulado: dict[str, tuple[float, int, int]] = {}

        for registro in alvo:
            chave = extrator_chave(registro)
            receita_atual, qtd_atual, transacoes_atuais = acumulado.get(
                chave, (0.0, 0, 0)
            )
            acumulado[chave] = (
                receita_atual + registro.valor_total,
                qtd_atual + registro.quantidade,
                transacoes_atuais + 1,
            )

        grupos = [
            MetricasGrupo(
                nome=chave,
                receita=round(receita, 2),
                quantidade=quantidade,
                transacoes=transacoes,
            )
            for chave, (receita, quantidade, transacoes) in acumulado.items()
        ]
        grupos.sort(
            key=lambda grupo: (-grupo.receita, -grupo.quantidade, grupo.nome.casefold())
        )
        return grupos
