Abaixo são apresentados dois exemplos de implementação orientada a objetos em Python 3 que ilustram o formato, o estilo e a estrutura esperados. Analise os padrões utilizados nos exemplos e implemente a tarefa solicitada ao final seguindo o mesmo padrão.

### Exemplo 1

**Tarefa:** Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de controle de estacionamento rotativo com cadastro de entradas/saídas, controle de capacidade, tolerância inicial, tarifa diferenciada por tipo de veículo e desconto para convênio.

**Implementação:**

```python
"""Sistema de controle de estacionamento rotativo."""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import math


TARIFA_PRIMEIRA_HORA = 10.0
TARIFA_HORA_ADICIONAL = 5.0
MINUTOS_TOLERANCIA = 15
DESCONTO_CONVENIO = 0.20


class TipoVeiculo(Enum):
    """Categorias de veículos aceitas no estacionamento."""

    CARRO = "carro"
    MOTO = "moto"


class ErroEstacionamento(Exception):
    """Exceção base para erros de regra de negócio do estacionamento."""


class VagaIndisponivelError(ErroEstacionamento):
    """Lançada quando não há vagas livres disponíveis."""


class TicketInvalidoError(ErroEstacionamento):
    """Lançada quando o ticket não existe ou já foi encerrado."""


@dataclass(frozen=True)
class SolicitacaoEntrada:
    """Dados necessários para registrar a entrada de um veículo."""

    placa: str
    tipo: TipoVeiculo
    horario: datetime
    possui_convenio: bool = False


@dataclass
class TicketEstacionamento:
    """Representa a permanência de um veículo no estacionamento."""

    placa: str
    tipo: TipoVeiculo
    entrada: datetime
    possui_convenio: bool = False
    saida: datetime | None = None
    valor_pago: float = 0.0

    @property
    def ativo(self) -> bool:
        """Indica se o veículo ainda está estacionado."""
        return self.saida is None

    def duracao_minutos(self) -> float:
        """Calcula o tempo total de permanência em minutos."""
        if self.saida is None:
            raise TicketInvalidoError("Saída ainda não foi registrada.")
        return (self.saida - self.entrada).total_seconds() / 60.0


class Estacionamento:
    """Gerencia entradas, saídas e cobrança de veículos."""

    MULTIPLICADOR_TIPO: dict[TipoVeiculo, float] = {
        TipoVeiculo.CARRO: 1.0,
        TipoVeiculo.MOTO: 0.6,
    }

    def __init__(self, capacidade_maxima: int) -> None:
        if capacidade_maxima <= 0:
            raise ValueError("A capacidade máxima deve ser positiva.")
        self._capacidade_maxima = capacidade_maxima
        self._tickets_ativos: dict[str, TicketEstacionamento] = {}
        self._historico: list[TicketEstacionamento] = []

    def registrar_entrada(self, solicitacao: SolicitacaoEntrada) -> TicketEstacionamento:
        """Registra a entrada de um veículo e emite um ticket."""
        placa_normalizada = self._normalizar_placa(solicitacao.placa)
        self._validar_entrada(placa_normalizada)

        ticket = TicketEstacionamento(
            placa=placa_normalizada,
            tipo=solicitacao.tipo,
            entrada=solicitacao.horario,
            possui_convenio=solicitacao.possui_convenio,
        )
        self._tickets_ativos[placa_normalizada] = ticket
        return ticket

    def registrar_saida(self, placa: str, horario_saida: datetime) -> TicketEstacionamento:
        """Encerra o ticket de um veículo e calcula o valor devido."""
        placa_normalizada = self._normalizar_placa(placa)
        ticket = self._obter_ticket_ativo(placa_normalizada)

        if horario_saida < ticket.entrada:
            raise ValueError("O horário de saída não pode ser anterior à entrada.")

        ticket.saida = horario_saida
        ticket.valor_pago = self._calcular_valor(ticket)

        del self._tickets_ativos[placa_normalizada]
        self._historico.append(ticket)
        return ticket

    def vagas_disponiveis(self) -> int:
        """Retorna a quantidade atual de vagas livres."""
        return self._capacidade_maxima - len(self._tickets_ativos)

    def _normalizar_placa(self, placa: str) -> str:
        """Padroniza e valida o formato básico da placa."""
        placa_limpa = placa.strip().upper()
        if len(placa_limpa) < 7:
            raise ValueError("Placa inválida.")
        return placa_limpa

    def _validar_entrada(self, placa: str) -> None:
        """Garante disponibilidade de vaga e unicidade do veículo."""
        if self.vagas_disponiveis() <= 0:
            raise VagaIndisponivelError("Estacionamento lotado.")
        if placa in self._tickets_ativos:
            raise ErroEstacionamento(f"Veículo {placa} já possui entrada ativa.")

    def _obter_ticket_ativo(self, placa: str) -> TicketEstacionamento:
        """Recupera um ticket ativo ou lança exceção."""
        ticket = self._tickets_ativos.get(placa)
        if ticket is None:
            raise TicketInvalidoError(f"Ticket ativo não encontrado para {placa}.")
        return ticket

    def _calcular_valor(self, ticket: TicketEstacionamento) -> float:
        """Calcula o valor final considerando tolerância, tipo e convênio."""
        minutos = ticket.duracao_minutos()
        if minutos <= MINUTOS_TOLERANCIA:
            return 0.0

        horas = math.ceil(minutos / 60.0)
        valor_base = TARIFA_PRIMEIRA_HORA + max(0, horas - 1) * TARIFA_HORA_ADICIONAL
        valor_categoria = valor_base * self.MULTIPLICADOR_TIPO[ticket.tipo]

        if ticket.possui_convenio:
            valor_categoria *= 1.0 - DESCONTO_CONVENIO
        return round(valor_categoria, 2)
```

### Exemplo 2

**Tarefa:** Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de controle de chamados de suporte técnico com ciclo de vida validado por máquina de estados, cálculo de prazo SLA por prioridade e geração de resumo consolidado.

**Implementação:**

```python
"""Sistema de controle de chamados de suporte técnico."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


class StatusChamado(Enum):
    """Estados possíveis no ciclo de vida de um chamado."""

    ABERTO = "aberto"
    EM_ATENDIMENTO = "em_atendimento"
    RESOLVIDO = "resolvido"
    ENCERRADO = "encerrado"


class PrioridadeChamado(Enum):
    """Níveis de prioridade de atendimento."""

    BAIXA = "baixa"
    MEDIA = "media"
    ALTA = "alta"
    CRITICA = "critica"


PRAZO_SLA_HORAS: dict[PrioridadeChamado, int] = {
    PrioridadeChamado.BAIXA: 72,
    PrioridadeChamado.MEDIA: 24,
    PrioridadeChamado.ALTA: 8,
    PrioridadeChamado.CRITICA: 2,
}

TRANSICOES_PERMITIDAS: dict[StatusChamado, set[StatusChamado]] = {
    StatusChamado.ABERTO: {StatusChamado.EM_ATENDIMENTO, StatusChamado.ENCERRADO},
    StatusChamado.EM_ATENDIMENTO: {StatusChamado.RESOLVIDO, StatusChamado.ENCERRADO},
    StatusChamado.RESOLVIDO: {StatusChamado.ENCERRADO, StatusChamado.EM_ATENDIMENTO},
    StatusChamado.ENCERRADO: set(),
}


class TransicaoStatusError(Exception):
    """Lançada quando uma mudança de status não é permitida."""


@dataclass(frozen=True)
class DadosAbertura:
    """Parâmetros de entrada para abertura de um novo chamado."""

    identificador: str
    solicitante: str
    descricao: str
    prioridade: PrioridadeChamado
    criado_em: datetime


@dataclass
class Chamado:
    """Representa um chamado aberto por um solicitante."""

    identificador: str
    solicitante: str
    descricao: str
    prioridade: PrioridadeChamado
    criado_em: datetime
    status: StatusChamado = StatusChamado.ABERTO
    historico: list[str] = field(default_factory=list)

    @property
    def prazo_limite(self) -> datetime:
        """Calcula o prazo máximo de resolução conforme o SLA."""
        horas = PRAZO_SLA_HORAS[self.prioridade]
        return self.criado_em + timedelta(hours=horas)

    def esta_atrasado(self, referencia: datetime) -> bool:
        """Verifica se o chamado ultrapassou o SLA sem estar finalizado."""
        finalizado = self.status in {StatusChamado.RESOLVIDO, StatusChamado.ENCERRADO}
        return not finalizado and referencia > self.prazo_limite


class CentralSuporte:
    """Gerencia a abertura, transição de estados e métricas de chamados."""

    def __init__(self) -> None:
        self._chamados: dict[str, Chamado] = {}

    def abrir_chamado(self, dados: DadosAbertura) -> Chamado:
        """Cria e armazena um novo chamado validando os campos essenciais."""
        if dados.identificador in self._chamados:
            raise ValueError(f"Chamado {dados.identificador} já existe.")
        if not dados.solicitante.strip() or not dados.descricao.strip():
            raise ValueError("Solicitante e descrição são obrigatórios.")

        chamado = Chamado(
            identificador=dados.identificador,
            solicitante=dados.solicitante.strip(),
            descricao=dados.descricao.strip(),
            prioridade=dados.prioridade,
            criado_em=dados.criado_em,
            historico=[f"{dados.criado_em.isoformat()}: aberto"],
        )
        self._chamados[dados.identificador] = chamado
        return chamado

    def alterar_status(
        self,
        identificador: str,
        novo_status: StatusChamado,
        momento: datetime,
    ) -> Chamado:
        """Executa uma transição de estado validada no chamado."""
        chamado = self._buscar_chamado(identificador)
        if novo_status not in TRANSICOES_PERMITIDAS[chamado.status]:
            raise TransicaoStatusError(
                f"Transição inválida de {chamado.status.value} para {novo_status.value}."
            )

        chamado.status = novo_status
        chamado.historico.append(f"{momento.isoformat()}: {novo_status.value}")
        return chamado

    def gerar_resumo_por_status(self, referencia: datetime) -> dict[str, int]:
        """Consolida a contagem de chamados por status e total de atrasados."""
        contagem = {status.value: 0 for status in StatusChamado}
        atrasados = 0
        for chamado in self._chamados.values():
            contagem[chamado.status.value] += 1
            if chamado.esta_atrasado(referencia):
                atrasados += 1
        contagem["atrasados"] = atrasados
        return contagem

    def _buscar_chamado(self, identificador: str) -> Chamado:
        """Retorna o chamado pelo identificador ou lança KeyError."""
        if identificador not in self._chamados:
            raise KeyError(f"Chamado {identificador} não encontrado.")
        return self._chamados[identificador]
```

---

### Tarefa a Implementar

Implemente em Python 3, utilizando programação orientada a objetos e apenas a biblioteca padrão, um sistema de **Carrinho de Compras** em um único arquivo `.py` com os seguintes requisitos funcionais:

1. **Entidades e Gestão de Itens**:
   - Modele produtos com identificador, nome, preço unitário, categoria (por exemplo: `alimentos`, `eletronicos`, `vestuario` e `livros`) e peso em quilogramas.
   - Permita adicionar produtos ao carrinho, atualizar quantidades e remover itens, validando que preços e pesos não sejam negativos e que quantidades sejam inteiros positivos.
   - Calcule o subtotal bruto de todos os itens presentes no carrinho.

2. **Aplicação de Cupons Cumulativos e Exclusivos**:
   - Suporte cupons de desconto do tipo percentual ou valor fixo, com regras opcionais de valor mínimo de compra e categoria elegível.
   - Diferencie cupons **exclusivos** (não podem ser combinados com nenhum outro cupom) de cupons **cumulativos** (podem ser combinados entre si).
   - Impeça aplicação duplicada do mesmo código de cupom, valide conflitos entre cupons exclusivos e cumulativos e garanta que o desconto total nunca ultrapasse o subtotal do carrinho.

3. **Regras de Frete**:
   - Calcule o frete com base no peso total dos itens, na modalidade escolhida (padrão ou expressa) e no valor líquido da compra após descontos.
   - Aplique frete grátis para compras na modalidade padrão acima de um valor mínimo configurado e utilize faixas de peso para o cálculo do frete quando aplicável.

4. **Cálculo de Impostos por Categoria de Produto**:
   - Defina alíquotas distintas por categoria de produto (incluindo isenção tributária para `livros`).
   - Calcule os impostos de forma discriminada por categoria, considerando proporcionalmente os descontos aplicados aos itens tributáveis.

5. **Resumo da Compra**:
   - Forneça um método que retorne um resumo estruturado contendo itens, subtotal bruto, descontos discriminados, impostos por categoria, valor do frete e total final da compra.

Seguindo o mesmo formato e estilo dos exemplos acima, forneça o código-fonte completo em Python 3 dentro de um único bloco de código.
