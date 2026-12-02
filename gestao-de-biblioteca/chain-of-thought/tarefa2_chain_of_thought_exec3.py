from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Optional, Sequence, Union


# ============================================================================
# Exceções de Domínio
# ============================================================================


class BibliotecaError(Exception):
    """Exceção base para todos os erros do sistema de gestão de biblioteca."""


class DadosInvalidosError(BibliotecaError):
    """Lançada quando argumentos ou configurações fornecidos são inválidos."""


class EntidadeNaoEncontradaError(BibliotecaError):
    """Base para erros de busca de entidades inexistentes."""


class LivroNaoEncontradoError(EntidadeNaoEncontradaError):
    """Lançada quando um livro não é localizado pelo ISBN."""


class UsuarioNaoEncontradoError(EntidadeNaoEncontradaError):
    """Lançada quando um usuário não é localizado pelo identificador."""


class EmprestimoNaoEncontradoError(EntidadeNaoEncontradaError):
    """Lançada quando um empréstimo não é localizado pelo identificador."""


class ReservaNaoEncontradaError(EntidadeNaoEncontradaError):
    """Lançada quando uma reserva não é localizada pelo identificador."""


class DuplicidadeError(BibliotecaError):
    """Base para violações de unicidade."""


class LivroDuplicadoError(DuplicidadeError):
    """Lançada ao tentar cadastrar um ISBN já existente."""


class UsuarioDuplicadoError(DuplicidadeError):
    """Lançada ao tentar cadastrar um identificador de usuário já existente."""


class ReservaDuplicadaError(DuplicidadeError):
    """Lançada quando o usuário já possui reserva ativa para o mesmo livro."""


class RegraNegocioError(BibliotecaError):
    """Base para violações de regras operacionais da biblioteca."""


class ExemplarIndisponivelError(RegraNegocioError):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class ExemplarDisponivelError(RegraNegocioError):
    """Lançada ao tentar reservar um livro que possui exemplares livres."""


class LimiteEmprestimosError(RegraNegocioError):
    """Lançada quando o usuário atinge o limite de empréstimos do seu perfil."""


class MultaPendenteError(RegraNegocioError):
    """Lançada quando multas pendentes bloqueiam novos empréstimos."""


class ReservaPrioritariaError(RegraNegocioError):
    """Lançada quando outro usuário possui prioridade na fila de reserva."""


class LivroJaEmprestadoError(RegraNegocioError):
    """Lançada ao tentar reservar um livro já emprestado ao mesmo usuário."""


class EstadoOperacaoError(RegraNegocioError):
    """Lançada quando uma transição de estado ou pagamento não é permitida."""


# ============================================================================
# Funções Auxiliares de Validação
# ============================================================================


def _validar_texto_obrigatorio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise DadosInvalidosError(f"O campo '{nome_campo}' deve ser um texto não vazio.")
    return valor.strip()


def _validar_inteiro_positivo(valor: int, nome_campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor <= 0:
        raise DadosInvalidosError(f"O campo '{nome_campo}' deve ser um inteiro positivo.")
    return valor


def _validar_data(valor: Optional[date], nome_campo: str) -> date:
    if valor is None:
        return date.today()
    if isinstance(valor, datetime) or not isinstance(valor, date):
        raise DadosInvalidosError(f"O campo '{nome_campo}' deve ser uma instância válida de date.")
    return valor


def _normalizar_valor_monetario(
    valor: Union[Decimal, int, float, str],
    nome_campo: str,
    *,
    permitir_zero: bool = False,
) -> Decimal:
    if isinstance(valor, bool):
        raise DadosInvalidosError(f"O campo '{nome_campo}' deve ser numérico.")
    try:
        quantia = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise DadosInvalidosError(f"O campo '{nome_campo}' possui formato monetário inválido.") from exc

    if not quantia.is_finite():
        raise DadosInvalidosError(f"O campo '{nome_campo}' deve ser um número finito.")

    quantia = quantia.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if quantia < Decimal("0.00") or (not permitir_zero and quantia == Decimal("0.00")):
        condicao = "maior ou igual a zero" if permitir_zero else "maior que zero"
        raise DadosInvalidosError(f"O campo '{nome_campo}' deve ser {condicao}.")
    return quantia


# ============================================================================
# Enumerações e Entidades de Domínio
# ============================================================================


class PerfilUsuario(Enum):
    """Perfis de usuário com limite de empréstimos simultâneos e prazo padrão."""

    ESTUDANTE = ("estudante", 3, 14)
    PROFESSOR = ("professor", 5, 30)
    COMUNIDADE = ("comunidade", 2, 7)

    def __init__(self, rotulo: str, limite_emprestimos: int, prazo_dias: int) -> None:
        self.rotulo = rotulo
        self.limite_emprestimos = limite_emprestimos
        self.prazo_dias = prazo_dias

    @classmethod
    def from_valor(cls, valor: Union[PerfilUsuario, str]) -> PerfilUsuario:
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str) or not valor.strip():
            raise DadosInvalidosError("Perfil de usuário inválido.")
        chave = valor.strip().casefold()
        for perfil in cls:
            if perfil.rotulo.casefold() == chave or perfil.name.casefold() == chave:
                return perfil
        raise DadosInvalidosError(f"Perfil de usuário desconhecido: {valor!r}.")


class StatusEmprestimo(Enum):
    ATIVO = "ativo"
    DEVOLVIDO = "devolvido"


class StatusReserva(Enum):
    ATIVA = "ativa"
    ATENDIDA = "atendida"
    CANCELADA = "cancelada"


@dataclass
class Livro:
    """Representa um título do acervo e seu controle de exemplares."""

    isbn: str
    titulo: str
    autor: str
    ano_publicacao: int
    total_exemplares: int
    exemplares_disponiveis: int = field(init=False)

    def __post_init__(self) -> None:
        self.isbn = _validar_texto_obrigatorio(self.isbn, "ISBN")
        self.titulo = _validar_texto_obrigatorio(self.titulo, "título")
        self.autor = _validar_texto_obrigatorio(self.autor, "autor")
        self.ano_publicacao = _validar_inteiro_positivo(self.ano_publicacao, "ano de publicação")
        self.total_exemplares = _validar_inteiro_positivo(
            self.total_exemplares, "quantidade de exemplares"
        )
        self.exemplares_disponiveis = self.total_exemplares

    def possui_disponibilidade(self) -> bool:
        return self.exemplares_disponiveis > 0

    def decrementar_disponibilidade(self) -> None:
        if self.exemplares_disponiveis <= 0:
            raise ExemplarIndisponivelError(f"Não há exemplares disponíveis para o ISBN '{self.isbn}'.")
        self.exemplares_disponiveis -= 1

    def incrementar_disponibilidade(self) -> None:
        if self.exemplares_disponiveis >= self.total_exemplares:
            raise EstadoOperacaoError(
                f"Todos os exemplares do livro '{self.isbn}' já constam como disponíveis."
            )
        self.exemplares_disponiveis += 1


@dataclass
class Usuario:
    """Representa um usuário cadastrado e seu saldo de multas pendentes."""

    identificador: str
    nome: str
    perfil: PerfilUsuario
    multa_pendente: Decimal = field(default=Decimal("0.00"))

    def __post_init__(self) -> None:
        self.identificador = _validar_texto_obrigatorio(self.identificador, "identificador")
        self.nome = _validar_texto_obrigatorio(self.nome, "nome")
        self.perfil = PerfilUsuario.from_valor(self.perfil)
        self.multa_pendente = _normalizar_valor_monetario(
            self.multa_pendente, "multa pendente", permitir_zero=True
        )

    def possui_multa_pendente(self) -> bool:
        return self.multa_pendente > Decimal("0.00")

    def adicionar_multa(self, valor: Decimal) -> None:
        quantia = _normalizar_valor_monetario(valor, "valor da multa", permitir_zero=True)
        self.multa_pendente = (self.multa_pendente + quantia).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    def abater_multa(self, valor: Decimal) -> Decimal:
        quantia = _normalizar_valor_monetario(valor, "valor de pagamento")
        if quantia > self.multa_pendente:
            raise EstadoOperacaoError(
                f"Pagamento (R$ {quantia:.2f}) excede a multa pendente (R$ {self.multa_pendente:.2f})."
            )
        self.multa_pendente = (self.multa_pendente - quantia).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        return self.multa_pendente


@dataclass
class Emprestimo:
    """Registro de empréstimo de um exemplar a um usuário."""

    id_emprestimo: str
    isbn: str
    id_usuario: str
    data_emprestimo: date
    data_prevista_devolucao: date
    data_devolucao_efetiva: Optional[date] = None
    multa_gerada: Decimal = field(default=Decimal("0.00"))
    status: StatusEmprestimo = StatusEmprestimo.ATIVO

    def esta_ativo(self) -> bool:
        return self.status == StatusEmprestimo.ATIVO

    def calcular_dias_atraso(self, data_referencia: date) -> int:
        if data_referencia < self.data_emprestimo:
            raise DadosInvalidosError("A data de devolução não pode ser anterior à data do empréstimo.")
        return max(0, (data_referencia - self.data_prevista_devolucao).days)

    def finalizar(self, data_devolucao: date, multa: Decimal) -> None:
        if not self.esta_ativo():
            raise EstadoOperacaoError(f"O empréstimo '{self.id_emprestimo}' já foi encerrado.")
        if data_devolucao < self.data_emprestimo:
            raise DadosInvalidosError("A data de devolução não pode ser anterior à data do empréstimo.")
        self.data_devolucao_efetiva = data_devolucao
        self.multa_gerada = _normalizar_valor_monetario(multa, "multa gerada", permitir_zero=True)
        self.status = StatusEmprestimo.DEVOLVIDO


@dataclass
class Reserva:
    """Registro de solicitação na fila FIFO de reserva de um livro."""

    id_reserva: str
    isbn: str
    id_usuario: str
    data_reserva: date
    status: StatusReserva = StatusReserva.ATIVA

    def esta_ativa(self) -> bool:
        return self.status == StatusReserva.ATIVA

    def marcar_atendida(self) -> None:
        if not self.esta_ativa():
            raise EstadoOperacaoError(f"A reserva '{self.id_reserva}' não está ativa.")
        self.status = StatusReserva.ATENDIDA

    def cancelar(self) -> None:
        if not self.esta_ativa():
            raise EstadoOperacaoError(f"A reserva '{self.id_reserva}' não está ativa.")
        self.status = StatusReserva.CANCELADA


@dataclass(frozen=True)
class ResultadoDevolucao:
    """Resumo retornado após a conclusão de uma devolução."""

    emprestimo: Emprestimo
    dias_atraso: int
    multa_aplicada: Decimal
    proximo_reservista_id: Optional[str]


@dataclass(frozen=True)
class RegistroPagamentoMulta:
    """Comprovante retornado ao quitar total ou parcialmente multas pendentes."""

    id_usuario: str
    valor_pago: Decimal
    saldo_restante: Decimal
    data_pagamento: date


# ============================================================================
# Cálculo Progressivo de Multas
# ============================================================================


@dataclass(frozen=True)
class FaixaMulta:
    """Define uma faixa progressiva de cobrança diária até um limite de dias."""

    ate_dia: Optional[int]
    valor_diario: Decimal

    def __post_init__(self) -> None:
        if self.ate_dia is not None:
            _validar_inteiro_positivo(self.ate_dia, "limite de dias da faixa")
        valor_normalizado = _normalizar_valor_monetario(
            self.valor_diario, "valor diário da faixa", permitir_zero=True
        )
        object.__setattr__(self, "valor_diario", valor_normalizado)


class CalculadoraMultaProgressiva:
    """Calcula multas por atraso utilizando faixas diárias progressivas e teto opcional."""

    FAIXAS_PADRAO: tuple[FaixaMulta, ...] = (
        FaixaMulta(ate_dia=5, valor_diario=Decimal("1.00")),
        FaixaMulta(ate_dia=15, valor_diario=Decimal("2.50")),
        FaixaMulta(ate_dia=None, valor_diario=Decimal("5.00")),
    )

    def __init__(
        self,
        faixas: Optional[Sequence[FaixaMulta]] = None,
        teto_maximo: Optional[Union[Decimal, int, float, str]] = Decimal("150.00"),
    ) -> None:
        faixas_config = tuple(faixas) if faixas is not None else self.FAIXAS_PADRAO
        if not faixas_config:
            raise DadosInvalidosError("É necessário informar ao menos uma faixa de multa.")

        limite_anterior = 0
        for indice, faixa in enumerate(faixas_config):
            if faixa.ate_dia is None:
                if indice != len(faixas_config) - 1:
                    raise DadosInvalidosError("A faixa sem limite superior deve ser a última.")
            else:
                if faixa.ate_dia <= limite_anterior:
                    raise DadosInvalidosError(
                        "Os limites de dias das faixas devem ser estritamente crescentes."
                    )
                limite_anterior = faixa.ate_dia

        self.faixas: tuple[FaixaMulta, ...] = faixas_config
        self.teto_maximo: Optional[Decimal] = (
            None
            if teto_maximo is None
            else _normalizar_valor_monetario(teto_maximo, "teto máximo", permitir_zero=True)
        )

    def calcular(self, dias_atraso: int) -> Decimal:
        if isinstance(dias_atraso, bool) or not isinstance(dias_atraso, int) or dias_atraso < 0:
            raise DadosInvalidosError("A quantidade de dias de atraso deve ser um inteiro >= 0.")
        if dias_atraso == 0:
            return Decimal("0.00")

        total = Decimal("0.00")
        limite_anterior = 0

        for faixa in self.faixas:
            if dias_atraso <= limite_anterior:
                break
            if faixa.ate_dia is None:
                dias_na_faixa = dias_atraso - limite_anterior
            else:
                dias_na_faixa = min(dias_atraso, faixa.ate_dia) - limite_anterior
            if dias_na_faixa > 0:
                total += Decimal(dias_na_faixa) * faixa.valor_diario
            if faixa.ate_dia is None:
                break
            limite_anterior = faixa.ate_dia

        if self.teto_maximo is not None:
            total = min(total, self.teto_maximo)

        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


# ============================================================================
# Serviço Principal: Biblioteca
# ============================================================================


class Biblioteca:
    """Fachada principal para gestão do acervo, usuários, empréstimos, reservas e multas."""

    def __init__(self, calculadora_multa: Optional[CalculadoraMultaProgressiva] = None) -> None:
        self._calculadora_multa = calculadora_multa or CalculadoraMultaProgressiva()
        self._livros: dict[str, Livro] = {}
        self._usuarios: dict[str, Usuario] = {}
        self._emprestimos: dict[str, Emprestimo] = {}
        self._emprestimos_ativos_por_usuario: dict[str, set[str]] = {}
        self._reservas: dict[str, Reserva] = {}
        self._filas_reserva_por_isbn: dict[str, deque[str]] = {}
        self._seq_emprestimo = 0
        self._seq_reserva = 0

    # ------------------------------------------------------------------------
    # Cadastro e Consulta de Livros
    # ------------------------------------------------------------------------

    def cadastrar_livro(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> Livro:
        livro = Livro(
            isbn=isbn,
            titulo=titulo,
            autor=autor,
            ano_publicacao=ano_publicacao,
            total_exemplares=quantidade_exemplares,
        )
        if livro.isbn in self._livros:
            raise LivroDuplicadoError(f"Já existe um livro cadastrado com o ISBN '{livro.isbn}'.")

        self._livros[livro.isbn] = livro
        self._filas_reserva_por_isbn[livro.isbn] = deque()
        return livro

    def consultar_livro_por_isbn(self, isbn: str) -> Optional[Livro]:
        isbn_limpo = _validar_texto_obrigatorio(isbn, "ISBN")
        return self._livros.get(isbn_limpo)

    def consultar_livros_por_titulo(self, titulo: str) -> list[Livro]:
        termo = _validar_texto_obrigatorio(titulo, "título").casefold()
        return sorted(
            (livro for livro in self._livros.values() if termo in livro.titulo.casefold()),
            key=lambda item: (item.titulo.casefold(), item.isbn),
        )

    def consultar_livros_por_autor(self, autor: str) -> list[Livro]:
        termo = _validar_texto_obrigatorio(autor, "autor").casefold()
        return sorted(
            (livro for livro in self._livros.values() if termo in livro.autor.casefold()),
            key=lambda item: (item.titulo.casefold(), item.isbn),
        )

    # ------------------------------------------------------------------------
    # Cadastro e Consulta de Usuários
    # ------------------------------------------------------------------------

    def cadastrar_usuario(
        self,
        identificador: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> Usuario:
        usuario = Usuario(identificador=identificador, nome=nome, perfil=perfil)
        if usuario.identificador in self._usuarios:
            raise UsuarioDuplicadoError(
                f"Já existe um usuário cadastrado com o identificador '{usuario.identificador}'."
            )

        self._usuarios[usuario.identificador] = usuario
        self._emprestimos_ativos_por_usuario[usuario.identificador] = set()
        return usuario

    def consultar_usuario(self, id_usuario: str) -> Optional[Usuario]:
        id_limpo = _validar_texto_obrigatorio(id_usuario, "identificador")
        return self._usuarios.get(id_limpo)

    # ------------------------------------------------------------------------
    # Controle de Empréstimo e Devolução
    # ------------------------------------------------------------------------

    def registrar_emprestimo(
        self,
        id_usuario: str,
        isbn: str,
        data_emprestimo: Optional[date] = None,
    ) -> Emprestimo:
        data_ref = _validar_data(data_emprestimo, "data de empréstimo")
        usuario = self._obter_usuario(id_usuario)
        livro = self._obter_livro(isbn)

        reserva_prioritaria = self._validar_elegibilidade_emprestimo(usuario, livro)

        if reserva_prioritaria is not None:
            self._filas_reserva_por_isbn[livro.isbn].popleft()
            reserva_prioritaria.marcar_atendida()

        livro.decrementar_disponibilidade()
        self._seq_emprestimo += 1
        id_emprestimo = f"EMP-{self._seq_emprestimo:05d}"
        data_prevista = data_ref + timedelta(days=usuario.perfil.prazo_dias)

        emprestimo = Emprestimo(
            id_emprestimo=id_emprestimo,
            isbn=livro.isbn,
            id_usuario=usuario.identificador,
            data_emprestimo=data_ref,
            data_prevista_devolucao=data_prevista,
        )
        self._emprestimos[id_emprestimo] = emprestimo
        self._emprestimos_ativos_por_usuario[usuario.identificador].add(id_emprestimo)
        return emprestimo

    def registrar_devolucao(
        self,
        id_emprestimo: str,
        data_devolucao: Optional[date] = None,
    ) -> ResultadoDevolucao:
        data_ref = _validar_data(data_devolucao, "data de devolução")
        emprestimo = self._obter_emprestimo(id_emprestimo)
        if not emprestimo.esta_ativo():
            raise EstadoOperacaoError(f"O empréstimo '{emprestimo.id_emprestimo}' já foi devolvido.")

        dias_atraso = emprestimo.calcular_dias_atraso(data_ref)
        multa = self._calculadora_multa.calcular(dias_atraso)

        livro = self._obter_livro(emprestimo.isbn)
        usuario = self._obter_usuario(emprestimo.id_usuario)

        emprestimo.finalizar(data_ref, multa)
        self._emprestimos_ativos_por_usuario[usuario.identificador].discard(emprestimo.id_emprestimo)
        livro.incrementar_disponibilidade()
        if multa > Decimal("0.00"):
            usuario.adicionar_multa(multa)

        proxima_reserva = self._obter_primeira_reserva_ativa(livro.isbn)
        proximo_reservista_id = proxima_reserva.id_usuario if proxima_reserva is not None else None

        return ResultadoDevolucao(
            emprestimo=emprestimo,
            dias_atraso=dias_atraso,
            multa_aplicada=multa,
            proximo_reservista_id=proximo_reservista_id,
        )

    def listar_emprestimos_ativos(self, id_usuario: Optional[str] = None) -> list[Emprestimo]:
        if id_usuario is not None:
            usuario = self._obter_usuario(id_usuario)
            ids = self._emprestimos_ativos_por_usuario[usuario.identificador]
            return sorted(
                (self._emprestimos[id_emp] for id_emp in ids),
                key=lambda emp: emp.id_emprestimo,
            )
        return sorted(
            (emp for emp in self._emprestimos.values() if emp.esta_ativo()),
            key=lambda emp: emp.id_emprestimo,
        )

    # ------------------------------------------------------------------------
    # Fila de Reservas
    # ------------------------------------------------------------------------

    def reservar_livro(
        self,
        id_usuario: str,
        isbn: str,
        data_reserva: Optional[date] = None,
    ) -> Reserva:
        data_ref = _validar_data(data_reserva, "data de reserva")
        usuario = self._obter_usuario(id_usuario)
        livro = self._obter_livro(isbn)

        if self._usuario_possui_emprestimo_ativo_livro(usuario.identificador, livro.isbn):
            raise LivroJaEmprestadoError(
                f"O usuário '{usuario.identificador}' já possui o livro '{livro.isbn}' emprestado."
            )
        if self._usuario_possui_reserva_ativa_livro(usuario.identificador, livro.isbn):
            raise ReservaDuplicadaError(
                f"O usuário '{usuario.identificador}' já possui reserva ativa para '{livro.isbn}'."
            )

        fila = self._filas_reserva_por_isbn[livro.isbn]
        if livro.possui_disponibilidade() and not fila:
            raise ExemplarDisponivelError(
                f"O livro '{livro.isbn}' possui exemplares disponíveis; realize o empréstimo diretamente."
            )

        self._seq_reserva += 1
        id_reserva = f"RES-{self._seq_reserva:05d}"
        reserva = Reserva(
            id_reserva=id_reserva,
            isbn=livro.isbn,
            id_usuario=usuario.identificador,
            data_reserva=data_ref,
        )
        self._reservas[id_reserva] = reserva
        fila.append(id_reserva)
        return reserva

    def cancelar_reserva(self, id_reserva: str) -> Reserva:
        reserva = self._obter_reserva(id_reserva)
        reserva.cancelar()
        fila = self._filas_reserva_por_isbn[reserva.isbn]
        try:
            fila.remove(reserva.id_reserva)
        except ValueError:
            pass
        return reserva

    def consultar_fila_reservas(self, isbn: str) -> list[Reserva]:
        livro = self._obter_livro(isbn)
        return [self._reservas[id_res] for id_res in self._filas_reserva_por_isbn[livro.isbn]]

    # ------------------------------------------------------------------------
    # Gestão de Multas
    # ------------------------------------------------------------------------

    def consultar_multa(self, id_usuario: str) -> Decimal:
        usuario = self._obter_usuario(id_usuario)
        return usuario.multa_pendente

    def quitar_multa(
        self,
        id_usuario: str,
        valor: Optional[Union[Decimal, int, float, str]] = None,
        data_pagamento: Optional[date] = None,
    ) -> RegistroPagamentoMulta:
        data_ref = _validar_data(data_pagamento, "data de pagamento")
        usuario = self._obter_usuario(id_usuario)
        if not usuario.possui_multa_pendente():
            raise EstadoOperacaoError(f"O usuário '{usuario.identificador}' não possui multas pendentes.")

        valor_pagamento = (
            usuario.multa_pendente
            if valor is None
            else _normalizar_valor_monetario(valor, "valor de pagamento")
        )
        saldo_restante = usuario.abater_multa(valor_pagamento)
        return RegistroPagamentoMulta(
            id_usuario=usuario.identificador,
            valor_pago=valor_pagamento,
            saldo_restante=saldo_restante,
            data_pagamento=data_ref,
        )

    # ------------------------------------------------------------------------
    # Auxiliares Internos
    # ------------------------------------------------------------------------

    def _obter_livro(self, isbn: str) -> Livro:
        isbn_limpo = _validar_texto_obrigatorio(isbn, "ISBN")
        livro = self._livros.get(isbn_limpo)
        if livro is None:
            raise LivroNaoEncontradoError(f"Livro com ISBN '{isbn_limpo}' não encontrado.")
        return livro

    def _obter_usuario(self, id_usuario: str) -> Usuario:
        id_limpo = _validar_texto_obrigatorio(id_usuario, "identificador")
        usuario = self._usuarios.get(id_limpo)
        if usuario is None:
            raise UsuarioNaoEncontradoError(f"Usuário '{id_limpo}' não encontrado.")
        return usuario

    def _obter_emprestimo(self, id_emprestimo: str) -> Emprestimo:
        id_limpo = _validar_texto_obrigatorio(id_emprestimo, "identificador do empréstimo")
        emprestimo = self._emprestimos.get(id_limpo)
        if emprestimo is None:
            raise EmprestimoNaoEncontradoError(f"Empréstimo '{id_limpo}' não encontrado.")
        return emprestimo

    def _obter_reserva(self, id_reserva: str) -> Reserva:
        id_limpo = _validar_texto_obrigatorio(id_reserva, "identificador da reserva")
        reserva = self._reservas.get(id_limpo)
        if reserva is None:
            raise ReservaNaoEncontradaError(f"Reserva '{id_limpo}' não encontrada.")
        return reserva

    def _contar_emprestimos_ativos(self, id_usuario: str) -> int:
        return len(self._emprestimos_ativos_por_usuario[id_usuario])

    def _usuario_possui_emprestimo_ativo_livro(self, id_usuario: str, isbn: str) -> bool:
        return any(
            self._emprestimos[id_emp].isbn == isbn
            for id_emp in self._emprestimos_ativos_por_usuario[id_usuario]
        )

    def _usuario_possui_reserva_ativa_livro(self, id_usuario: str, isbn: str) -> bool:
        return any(
            self._reservas[id_res].id_usuario == id_usuario
            for id_res in self._filas_reserva_por_isbn[isbn]
        )

    def _obter_primeira_reserva_ativa(self, isbn: str) -> Optional[Reserva]:
        fila = self._filas_reserva_por_isbn[isbn]
        if not fila:
            return None
        return self._reservas[fila[0]]

    def _validar_elegibilidade_emprestimo(self, usuario: Usuario, livro: Livro) -> Optional[Reserva]:
        if usuario.possui_multa_pendente():
            raise MultaPendenteError(
                f"Usuário '{usuario.identificador}' bloqueado por multa pendente "
                f"de R$ {usuario.multa_pendente:.2f}."
            )

        ativos = self._contar_emprestimos_ativos(usuario.identificador)
        if ativos >= usuario.perfil.limite_emprestimos:
            raise LimiteEmprestimosError(
                f"Usuário '{usuario.identificador}' atingiu o limite de "
                f"{usuario.perfil.limite_emprestimos} empréstimos simultâneos."
            )

        if not livro.possui_disponibilidade():
            raise ExemplarIndisponivelError(
                f"Não há exemplares disponíveis do livro '{livro.isbn}'."
            )

        primeira_reserva = self._obter_primeira_reserva_ativa(livro.isbn)
        if primeira_reserva is not None:
            if primeira_reserva.id_usuario != usuario.identificador:
                raise ReservaPrioritariaError(
                    f"O livro '{livro.isbn}' está reservado prioritariamente para o usuário "
                    f"'{primeira_reserva.id_usuario}'."
                )
            return primeira_reserva

        return None


# ============================================================================
# Demonstração e Verificação dos Cenários de Uso
# ============================================================================


def executar_demonstracao() -> None:
    biblioteca = Biblioteca()

    # 1. Cadastro de livros e consultas
    biblioteca.cadastrar_livro("978-85-359-0277-8", "Dom Casmurro", "Machado de Assis", 1899, 1)
    biblioteca.cadastrar_livro("978-0-13-468599-1", "Effective Python", "Brett Slatkin", 2019, 2)
    biblioteca.cadastrar_livro("978-85-7522-563-9", "Python Fluente", "Luciano Ramalho", 2015, 1)

    assert len(biblioteca.consultar_livros_por_titulo("python")) == 2
    assert len(biblioteca.consultar_livros_por_autor("machado")) == 1
    assert biblioteca.consultar_livro_por_isbn("978-85-359-0277-8") is not None

    # 2. Cadastro de usuários
    biblioteca.cadastrar_usuario("U1", "Ana Silva", PerfilUsuario.ESTUDANTE)
    biblioteca.cadastrar_usuario("U2", "Carlos Mendes", "professor")
    biblioteca.cadastrar_usuario("U3", "Maria Souza", PerfilUsuario.COMUNIDADE)

    # 3. Empréstimo e fila de reserva FIFO
    emp1 = biblioteca.registrar_emprestimo("U3", "978-85-359-0277-8", date(2026, 1, 1))
    assert emp1.data_prevista_devolucao == date(2026, 1, 8)  # Comunidade: 7 dias

    res_u1 = biblioteca.reservar_livro("U1", "978-85-359-0277-8", date(2026, 1, 2))
    res_u2 = biblioteca.reservar_livro("U2", "978-85-359-0277-8", date(2026, 1, 3))
    assert [r.id_usuario for r in biblioteca.consultar_fila_reservas("978-85-359-0277-8")] == ["U1", "U2"]

    # 4. Devolução com atraso de 12 dias -> 5 * 1.00 + 7 * 2.50 = 22.50
    retorno = biblioteca.registrar_devolucao(emp1.id_emprestimo, date(2026, 1, 20))
    assert retorno.dias_atraso == 12
    assert retorno.multa_aplicada == Decimal("22.50")
    assert retorno.proximo_reservista_id == "U1"
    assert biblioteca.consultar_multa("U3") == Decimal("22.50")

    # 5. Garantia de prioridade do primeiro da fila de reserva
    try:
        biblioteca.registrar_emprestimo("U2", "978-85-359-0277-8", date(2026, 1, 20))
        raise AssertionError("Deveria bloquear empréstimo fora da ordem de reserva.")
    except ReservaPrioritariaError:
        pass

    emp_u1 = biblioteca.registrar_emprestimo("U1", "978-85-359-0277-8", date(2026, 1, 20))
    assert res_u1.status == StatusReserva.ATENDIDA
    assert emp_u1.data_prevista_devolucao == date(2026, 2, 3)  # Estudante: 14 dias

    # Cancelamento de reserva da fila
    biblioteca.cancelar_reserva(res_u2.id_reserva)
    assert res_u2.status == StatusReserva.CANCELADA
    assert biblioteca.consultar_fila_reservas("978-85-359-0277-8") == []

    # 6. Bloqueio por multa pendente e quitação parcial/total
    try:
        biblioteca.registrar_emprestimo("U3", "978-0-13-468599-1", date(2026, 1, 21))
        raise AssertionError("Deveria bloquear empréstimo com multa pendente.")
    except MultaPendenteError:
        pass

    pgto_parcial = biblioteca.quitar_multa("U3", "10.00", date(2026, 1, 21))
    assert pgto_parcial.saldo_restante == Decimal("12.50")

    pgto_final = biblioteca.quitar_multa("U3", data_pagamento=date(2026, 1, 21))
    assert pgto_final.saldo_restante == Decimal("0.00")

    # Após quitar a multa, U3 pode voltar a emprestar respeitando o limite (2 para Comunidade)
    biblioteca.registrar_emprestimo("U3", "978-0-13-468599-1", date(2026, 1, 21))
    biblioteca.registrar_emprestimo("U3", "978-85-7522-563-9", date(2026, 1, 21))
    try:
        biblioteca.registrar_emprestimo("U3", "978-0-13-468599-1", date(2026, 1, 21))
        raise AssertionError("Deveria bloquear ao exceder o limite de empréstimos do perfil.")
    except LimiteEmprestimosError:
        pass

    print("Todos os cenários do sistema de Gestão de Biblioteca foram validados com sucesso.")


if __name__ == "__main__":
    executar_demonstracao()
