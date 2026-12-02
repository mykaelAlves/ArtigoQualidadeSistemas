from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import re
from typing import Optional, Sequence, Union


# =============================================================================
# Exceções de Domínio
# =============================================================================


class BibliotecaError(Exception):
    """Exceção base para erros do sistema de gestão de biblioteca."""


class ValidacaoError(BibliotecaError, ValueError):
    """Erro de validação de dados de entrada."""


class EntidadeJaExisteError(BibliotecaError):
    """Lançada ao tentar cadastrar entidade com identificador duplicado."""


class EntidadeNaoEncontradaError(BibliotecaError, LookupError):
    """Lançada quando uma entidade solicitada não é encontrada."""


class RegraNegocioError(BibliotecaError):
    """Exceção base para violações de regras de negócio."""


class LivroIndisponivelError(RegraNegocioError):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class LimiteEmprestimosError(RegraNegocioError):
    """Lançada quando o usuário atinge o limite de empréstimos do seu perfil."""


class UsuarioComMultaPendenteError(RegraNegocioError):
    """Lançada quando o usuário possui multas pendentes que bloqueiam empréstimos."""


class ReservaInvalidaError(RegraNegocioError):
    """Lançada quando uma tentativa de reserva viola as regras da fila."""


class PrioridadeReservaError(RegraNegocioError):
    """Lançada quando outro usuário tenta emprestar livro reservado para o primeiro da fila."""


class EmprestimoJaEncerradoError(RegraNegocioError):
    """Lançada ao tentar devolver um empréstimo que já foi encerrado."""


class ReservaJaEncerradaError(RegraNegocioError):
    """Lançada ao tentar cancelar uma reserva que não está mais ativa."""


class QuitacaoMultaError(RegraNegocioError):
    """Lançada quando a operação de pagamento/quitação de multas é inválida."""


# =============================================================================
# Utilitários de Validação e Normalização
# =============================================================================

_CENTAVOS = Decimal("0.01")


def _validar_texto_nao_vazio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str) or not valor.strip():
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser um texto não vazio.")
    return valor.strip()


def _validar_inteiro_positivo(valor: int, nome_campo: str, minimo: int = 1) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or valor < minimo:
        raise ValidacaoError(
            f"O campo '{nome_campo}' deve ser um número inteiro maior ou igual a {minimo}."
        )
    return valor


def _validar_data(valor: Optional[date], nome_campo: str) -> date:
    if valor is None:
        return date.today()
    if isinstance(valor, datetime) or not isinstance(valor, date):
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser uma instância de datetime.date.")
    return valor


def _validar_data_hora(valor: Optional[datetime], nome_campo: str) -> datetime:
    if valor is None:
        return datetime.now()
    if not isinstance(valor, datetime):
        raise ValidacaoError(
            f"O campo '{nome_campo}' deve ser uma instância de datetime.datetime."
        )
    return valor


def _normalizar_isbn(isbn: str) -> str:
    texto = _validar_texto_nao_vazio(isbn, "isbn")
    normalizado = re.sub(r"[\s-]+", "", texto).upper()
    if not normalizado:
        raise ValidacaoError("O ISBN informado não contém caracteres válidos.")
    return normalizado


def _converter_decimal(valor: Union[Decimal, int, str], nome_campo: str) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoError(f"O campo '{nome_campo}' não aceita valores booleanos.")
    if isinstance(valor, float):
        raise ValidacaoError(
            f"Use Decimal, int ou str para o campo monetário '{nome_campo}' para evitar imprecisão."
        )
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor).strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValidacaoError(f"Valor inválido para '{nome_campo}': {valor!r}.") from exc
    if not dec.is_finite():
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser um número finito.")
    return dec.quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


# =============================================================================
# Enumerações e Políticas
# =============================================================================


class PerfilUsuario(str, Enum):
    """Perfis suportados para usuários da biblioteca."""

    ESTUDANTE = "estudante"
    PROFESSOR = "professor"
    COMUNIDADE = "comunidade"

    @classmethod
    def converter(cls, valor: Union[PerfilUsuario, str]) -> PerfilUsuario:
        if isinstance(valor, cls):
            return valor
        if not isinstance(valor, str):
            raise ValidacaoError("O perfil do usuário deve ser uma string ou PerfilUsuario.")
        normalizado = valor.strip().lower()
        for perfil in cls:
            if perfil.value == normalizado:
                return perfil
        perfis_validos = ", ".join(p.value for p in cls)
        raise ValidacaoError(f"Perfil inválido '{valor}'. Perfis válidos: {perfis_validos}.")


@dataclass(frozen=True)
class RegrasPerfil:
    """Define limites de empréstimos simultâneos e prazo padrão por perfil."""

    limite_emprestimos: int
    prazo_dias: int

    def __post_init__(self) -> None:
        _validar_inteiro_positivo(self.limite_emprestimos, "limite_emprestimos", minimo=1)
        _validar_inteiro_positivo(self.prazo_dias, "prazo_dias", minimo=1)


REGRAS_PERFIL_PADRAO: dict[PerfilUsuario, RegrasPerfil] = {
    PerfilUsuario.ESTUDANTE: RegrasPerfil(limite_emprestimos=3, prazo_dias=14),
    PerfilUsuario.PROFESSOR: RegrasPerfil(limite_emprestimos=5, prazo_dias=30),
    PerfilUsuario.COMUNIDADE: RegrasPerfil(limite_emprestimos=2, prazo_dias=7),
}


class StatusEmprestimo(str, Enum):
    """Estados possíveis de um empréstimo."""

    ATIVO = "ativo"
    DEVOLVIDO = "devolvido"


class StatusReserva(str, Enum):
    """Estados possíveis de uma reserva na fila."""

    ATIVA = "ativa"
    ATENDIDA = "atendida"
    CANCELADA = "cancelada"


@dataclass(frozen=True)
class FaixaMulta:
    """Representa uma faixa diária de multa progressiva até `ate_dias` (inclusivo)."""

    ate_dias: Optional[int]
    valor_diario: Decimal

    def __post_init__(self) -> None:
        if self.ate_dias is not None:
            _validar_inteiro_positivo(self.ate_dias, "ate_dias", minimo=1)
        valor = _converter_decimal(self.valor_diario, "valor_diario")
        if valor < Decimal("0.00"):
            raise ValidacaoError("O valor diário da multa não pode ser negativo.")
        object.__setattr__(self, "valor_diario", valor)


class PoliticaMulta:
    """Calcula multas de atraso de forma progressiva por faixas crescentes."""

    def __init__(
        self,
        faixas: Sequence[FaixaMulta],
        teto_maximo: Optional[Union[Decimal, int, str]] = None,
    ) -> None:
        if not faixas:
            raise ValidacaoError("A política de multa deve conter ao menos uma faixa.")

        lista_faixas = list(faixas)
        limite_anterior = 0
        for indice, faixa in enumerate(lista_faixas):
            eh_ultima = indice == len(lista_faixas) - 1
            if faixa.ate_dias is None:
                if not eh_ultima:
                    raise ValidacaoError("Apenas a última faixa pode ter 'ate_dias=None'.")
            else:
                if faixa.ate_dias <= limite_anterior:
                    raise ValidacaoError(
                        "Os limites de dias das faixas devem estar em ordem estritamente crescente."
                    )
                limite_anterior = faixa.ate_dias

        if lista_faixas[-1].ate_dias is not None:
            raise ValidacaoError(
                "A última faixa da política deve possuir 'ate_dias=None' para cobrir atrasos longos."
            )

        teto_convertido: Optional[Decimal] = None
        if teto_maximo is not None:
            teto_convertido = _converter_decimal(teto_maximo, "teto_maximo")
            if teto_convertido < Decimal("0.00"):
                raise ValidacaoError("O teto máximo da multa não pode ser negativo.")

        self._faixas: tuple[FaixaMulta, ...] = tuple(lista_faixas)
        self._teto_maximo: Optional[Decimal] = teto_convertido

    @classmethod
    def padrao(cls) -> PoliticaMulta:
        """Política progressiva padrão: 1-5 dias R$2,00; 6-15 dias R$4,00; 16+ dias R$7,00; teto R$150,00."""
        return cls(
            faixas=[
                FaixaMulta(ate_dias=5, valor_diario=Decimal("2.00")),
                FaixaMulta(ate_dias=15, valor_diario=Decimal("4.00")),
                FaixaMulta(ate_dias=None, valor_diario=Decimal("7.00")),
            ],
            teto_maximo=Decimal("150.00"),
        )

    @property
    def faixas(self) -> tuple[FaixaMulta, ...]:
        return self._faixas

    @property
    def teto_maximo(self) -> Optional[Decimal]:
        return self._teto_maximo

    def calcular(self, dias_atraso: int) -> Decimal:
        """Calcula o valor da multa progressiva para a quantidade de dias em atraso."""
        if isinstance(dias_atraso, bool) or not isinstance(dias_atraso, int):
            raise ValidacaoError("A quantidade de dias de atraso deve ser um inteiro.")
        if dias_atraso <= 0:
            return Decimal("0.00")

        total = Decimal("0.00")
        inicio_faixa = 0
        for faixa in self._faixas:
            if faixa.ate_dias is None:
                dias_na_faixa = max(0, dias_atraso - inicio_faixa)
                total += Decimal(dias_na_faixa) * faixa.valor_diario
                break

            dias_na_faixa = max(0, min(dias_atraso, faixa.ate_dias) - inicio_faixa)
            total += Decimal(dias_na_faixa) * faixa.valor_diario
            inicio_faixa = faixa.ate_dias
            if dias_atraso <= faixa.ate_dias:
                break

        if self._teto_maximo is not None:
            total = min(total, self._teto_maximo)

        return total.quantize(_CENTAVOS, rounding=ROUND_HALF_UP)


# =============================================================================
# Entidades de Domínio e Estruturas de Retorno
# =============================================================================


@dataclass(frozen=True)
class RegistroMulta:
    """Registro de lançamento ou pagamento de multa no histórico do usuário."""

    tipo: str  # "aplicacao" ou "quitacao"
    valor: Decimal
    data_registro: date
    emprestimo_id: Optional[str] = None
    dias_atraso: int = 0


@dataclass(frozen=True)
class ResumoMultasUsuario:
    """Resumo financeiro das multas de um usuário."""

    usuario_id: str
    saldo_pendente: Decimal
    bloqueado_para_emprestimo: bool
    historico: tuple[RegistroMulta, ...]


@dataclass(frozen=True)
class ComprovanteQuitacao:
    """Comprovante retornado após pagamento total ou parcial de multas."""

    usuario_id: str
    valor_pago: Decimal
    saldo_restante: Decimal
    data_pagamento: date


class Livro:
    """Representa um título no acervo da biblioteca e seu controle de exemplares."""

    def __init__(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> None:
        self._isbn = _validar_texto_nao_vazio(isbn, "isbn")
        self._isbn_normalizado = _normalizar_isbn(self._isbn)
        self._titulo = _validar_texto_nao_vazio(titulo, "titulo")
        self._autor = _validar_texto_nao_vazio(autor, "autor")
        self._ano_publicacao = _validar_inteiro_positivo(
            ano_publicacao, "ano_publicacao", minimo=1
        )
        self._quantidade_total = _validar_inteiro_positivo(
            quantidade_exemplares, "quantidade_exemplares", minimo=1
        )
        self._quantidade_disponivel = self._quantidade_total

    @property
    def isbn(self) -> str:
        return self._isbn

    @property
    def isbn_normalizado(self) -> str:
        return self._isbn_normalizado

    @property
    def titulo(self) -> str:
        return self._titulo

    @property
    def autor(self) -> str:
        return self._autor

    @property
    def ano_publicacao(self) -> int:
        return self._ano_publicacao

    @property
    def quantidade_total(self) -> int:
        return self._quantidade_total

    @property
    def quantidade_disponivel(self) -> int:
        return self._quantidade_disponivel

    def esta_disponivel(self) -> bool:
        return self._quantidade_disponivel > 0

    def decrementar_disponivel(self) -> None:
        if self._quantidade_disponivel <= 0:
            raise LivroIndisponivelError(
                f"Não há exemplares disponíveis do livro '{self._titulo}' (ISBN {self._isbn})."
            )
        self._quantidade_disponivel -= 1

    def incrementar_disponivel(self) -> None:
        if self._quantidade_disponivel >= self._quantidade_total:
            raise RegraNegocioError(
                f"Estoque disponível do livro '{self._titulo}' já está no limite total."
            )
        self._quantidade_disponivel += 1

    def __repr__(self) -> str:
        return (
            f"Livro(isbn={self._isbn!r}, titulo={self._titulo!r}, autor={self._autor!r}, "
            f"ano_publicacao={self._ano_publicacao}, "
            f"disponiveis={self._quantidade_disponivel}/{self._quantidade_total})"
        )


class Usuario:
    """Representa um usuário cadastrado e seu saldo de multas."""

    def __init__(
        self,
        usuario_id: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> None:
        self._usuario_id = _validar_texto_nao_vazio(usuario_id, "usuario_id")
        self._nome = _validar_texto_nao_vazio(nome, "nome")
        self._perfil = PerfilUsuario.converter(perfil)
        self._multas_pendentes = Decimal("0.00")
        self._historico_multas: list[RegistroMulta] = []

    @property
    def usuario_id(self) -> str:
        return self._usuario_id

    @property
    def nome(self) -> str:
        return self._nome

    @property
    def perfil(self) -> PerfilUsuario:
        return self._perfil

    @property
    def multas_pendentes(self) -> Decimal:
        return self._multas_pendentes

    @property
    def historico_multas(self) -> tuple[RegistroMulta, ...]:
        return tuple(self._historico_multas)

    def registrar_multa(
        self,
        valor: Decimal,
        emprestimo_id: str,
        dias_atraso: int,
        data_registro: date,
    ) -> None:
        valor_convertido = _converter_decimal(valor, "valor")
        if valor_convertido <= Decimal("0.00"):
            return
        self._multas_pendentes = (self._multas_pendentes + valor_convertido).quantize(
            _CENTAVOS, rounding=ROUND_HALF_UP
        )
        self._historico_multas.append(
            RegistroMulta(
                tipo="aplicacao",
                valor=valor_convertido,
                data_registro=data_registro,
                emprestimo_id=emprestimo_id,
                dias_atraso=dias_atraso,
            )
        )

    def quitar_multa(
        self,
        valor: Optional[Union[Decimal, int, str]] = None,
        data_pagamento: Optional[date] = None,
    ) -> ComprovanteQuitacao:
        if self._multas_pendentes <= Decimal("0.00"):
            raise QuitacaoMultaError(
                f"O usuário '{self._usuario_id}' não possui multas pendentes para quitação."
            )

        data_efetiva = _validar_data(data_pagamento, "data_pagamento")
        if valor is None:
            valor_pago = self._multas_pendentes
        else:
            valor_pago = _converter_decimal(valor, "valor")
            if valor_pago <= Decimal("0.00"):
                raise ValidacaoError("O valor de pagamento da multa deve ser maior que zero.")
            if valor_pago > self._multas_pendentes:
                raise QuitacaoMultaError(
                    f"Valor informado (R$ {valor_pago}) excede o saldo pendente (R$ {self._multas_pendentes})."
                )

        self._multas_pendentes = (self._multas_pendentes - valor_pago).quantize(
            _CENTAVOS, rounding=ROUND_HALF_UP
        )
        self._historico_multas.append(
            RegistroMulta(
                tipo="quitacao",
                valor=valor_pago,
                data_registro=data_efetiva,
            )
        )
        return ComprovanteQuitacao(
            usuario_id=self._usuario_id,
            valor_pago=valor_pago,
            saldo_restante=self._multas_pendentes,
            data_pagamento=data_efetiva,
        )

    def __repr__(self) -> str:
        return (
            f"Usuario(usuario_id={self._usuario_id!r}, nome={self._nome!r}, "
            f"perfil={self._perfil.value!r}, multas_pendentes=Decimal({str(self._multas_pendentes)!r}))"
        )


class Emprestimo:
    """Representa um empréstimo de exemplar para um usuário."""

    def __init__(
        self,
        emprestimo_id: str,
        isbn: str,
        usuario_id: str,
        data_emprestimo: date,
        data_prevista_devolucao: date,
    ) -> None:
        self._emprestimo_id = emprestimo_id
        self._isbn = isbn
        self._usuario_id = usuario_id
        self._data_emprestimo = data_emprestimo
        self._data_prevista_devolucao = data_prevista_devolucao
        self._data_devolucao_efetiva: Optional[date] = None
        self._multa_aplicada = Decimal("0.00")
        self._status = StatusEmprestimo.ATIVO

    @property
    def emprestimo_id(self) -> str:
        return self._emprestimo_id

    @property
    def isbn(self) -> str:
        return self._isbn

    @property
    def usuario_id(self) -> str:
        return self._usuario_id

    @property
    def data_emprestimo(self) -> date:
        return self._data_emprestimo

    @property
    def data_prevista_devolucao(self) -> date:
        return self._data_prevista_devolucao

    @property
    def data_devolucao_efetiva(self) -> Optional[date]:
        return self._data_devolucao_efetiva

    @property
    def multa_aplicada(self) -> Decimal:
        return self._multa_aplicada

    @property
    def status(self) -> StatusEmprestimo:
        return self._status

    @property
    def esta_ativo(self) -> bool:
        return self._status == StatusEmprestimo.ATIVO

    def dias_em_atraso(self, data_referencia: Optional[date] = None) -> int:
        ref = _validar_data(data_referencia, "data_referencia")
        return max(0, (ref - self._data_prevista_devolucao).days)

    def encerrar(self, data_devolucao: date, multa: Decimal) -> None:
        if not self.esta_ativo:
            raise EmprestimoJaEncerradoError(
                f"O empréstimo '{self._emprestimo_id}' já foi encerrado."
            )
        if data_devolucao < self._data_emprestimo:
            raise ValidacaoError(
                "A data de devolução efetiva não pode ser anterior à data do empréstimo."
            )
        self._data_devolucao_efetiva = data_devolucao
        self._multa_aplicada = _converter_decimal(multa, "multa")
        self._status = StatusEmprestimo.DEVOLVIDO

    def __repr__(self) -> str:
        return (
            f"Emprestimo(id={self._emprestimo_id!r}, isbn={self._isbn!r}, "
            f"usuario_id={self._usuario_id!r}, status={self._status.value!r}, "
            f"prevista={self._data_prevista_devolucao.isoformat()})"
        )


class Reserva:
    """Representa uma entrada na fila FIFO de reserva de um livro."""

    def __init__(
        self,
        reserva_id: str,
        isbn: str,
        usuario_id: str,
        data_reserva: datetime,
    ) -> None:
        self._reserva_id = reserva_id
        self._isbn = isbn
        self._usuario_id = usuario_id
        self._data_reserva = data_reserva
        self._status = StatusReserva.ATIVA

    @property
    def reserva_id(self) -> str:
        return self._reserva_id

    @property
    def isbn(self) -> str:
        return self._isbn

    @property
    def usuario_id(self) -> str:
        return self._usuario_id

    @property
    def data_reserva(self) -> datetime:
        return self._data_reserva

    @property
    def status(self) -> StatusReserva:
        return self._status

    def marcar_atendida(self) -> None:
        if self._status != StatusReserva.ATIVA:
            raise ReservaJaEncerradaError(
                f"A reserva '{self._reserva_id}' não está ativa."
            )
        self._status = StatusReserva.ATENDIDA

    def cancelar(self) -> None:
        if self._status != StatusReserva.ATIVA:
            raise ReservaJaEncerradaError(
                f"A reserva '{self._reserva_id}' não está ativa e não pode ser cancelada."
            )
        self._status = StatusReserva.CANCELADA

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._reserva_id!r}, isbn={self._isbn!r}, "
            f"usuario_id={self._usuario_id!r}, status={self._status.value!r})"
        )


# =============================================================================
# Serviço Principal: Biblioteca
# =============================================================================


class Biblioteca:
    """Coordena acervo, usuários, empréstimos, devoluções, reservas FIFO e multas."""

    def __init__(
        self,
        politica_multa: Optional[PoliticaMulta] = None,
        regras_perfil: Optional[dict[PerfilUsuario, RegrasPerfil]] = None,
        limite_multa_bloqueio: Union[Decimal, int, str] = Decimal("0.00"),
    ) -> None:
        self._politica_multa = politica_multa or PoliticaMulta.padrao()
        self._regras_perfil = dict(REGRAS_PERFIL_PADRAO)
        if regras_perfil is not None:
            for perfil, regra in regras_perfil.items():
                self._regras_perfil[PerfilUsuario.converter(perfil)] = regra

        limite_bloqueio = _converter_decimal(limite_multa_bloqueio, "limite_multa_bloqueio")
        if limite_bloqueio < Decimal("0.00"):
            raise ValidacaoError("O limite de multa para bloqueio não pode ser negativo.")
        self._limite_multa_bloqueio = limite_bloqueio

        self._livros: dict[str, Livro] = {}
        self._usuarios: dict[str, Usuario] = {}
        self._emprestimos: dict[str, Emprestimo] = {}
        self._reservas_por_id: dict[str, Reserva] = {}
        self._filas_reserva: dict[str, deque[Reserva]] = {}
        self._sequencia_emprestimo = 0
        self._sequencia_reserva = 0

    # -------------------------------------------------------------------------
    # Cadastro e Consulta de Livros
    # -------------------------------------------------------------------------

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
            quantidade_exemplares=quantidade_exemplares,
        )
        if livro.isbn_normalizado in self._livros:
            raise EntidadeJaExisteError(
                f"Já existe um livro cadastrado com o ISBN '{livro.isbn}'."
            )
        self._livros[livro.isbn_normalizado] = livro
        self._filas_reserva[livro.isbn_normalizado] = deque()
        return livro

    def consultar_livro_por_isbn(self, isbn: str) -> Optional[Livro]:
        chave = _normalizar_isbn(isbn)
        return self._livros.get(chave)

    def consultar_livros_por_titulo(self, titulo: str) -> list[Livro]:
        termo = _validar_texto_nao_vazio(titulo, "titulo").casefold()
        return [
            livro for livro in self._livros.values() if termo in livro.titulo.casefold()
        ]

    def consultar_livros_por_autor(self, autor: str) -> list[Livro]:
        termo = _validar_texto_nao_vazio(autor, "autor").casefold()
        return [
            livro for livro in self._livros.values() if termo in livro.autor.casefold()
        ]

    def consultar_livros(
        self,
        isbn: Optional[str] = None,
        titulo: Optional[str] = None,
        autor: Optional[str] = None,
    ) -> list[Livro]:
        """Consulta livros combinando opcionalmente ISBN, título e autor."""
        resultados = list(self._livros.values())
        if isbn is not None:
            chave = _normalizar_isbn(isbn)
            resultados = [l for l in resultados if l.isbn_normalizado == chave]
        if titulo is not None:
            termo_titulo = _validar_texto_nao_vazio(titulo, "titulo").casefold()
            resultados = [l for l in resultados if termo_titulo in l.titulo.casefold()]
        if autor is not None:
            termo_autor = _validar_texto_nao_vazio(autor, "autor").casefold()
            resultados = [l for l in resultados if termo_autor in l.autor.casefold()]
        return resultados

    # -------------------------------------------------------------------------
    # Cadastro e Consulta de Usuários
    # -------------------------------------------------------------------------

    def cadastrar_usuario(
        self,
        usuario_id: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> Usuario:
        usuario = Usuario(usuario_id=usuario_id, nome=nome, perfil=perfil)
        if usuario.usuario_id in self._usuarios:
            raise EntidadeJaExisteError(
                f"Já existe um usuário cadastrado com o identificador '{usuario.usuario_id}'."
            )
        self._usuarios[usuario.usuario_id] = usuario
        return usuario

    def obter_usuario(self, usuario_id: str) -> Usuario:
        chave = _validar_texto_nao_vazio(usuario_id, "usuario_id")
        usuario = self._usuarios.get(chave)
        if usuario is None:
            raise EntidadeNaoEncontradaError(f"Usuário '{chave}' não encontrado.")
        return usuario

    def obter_regras_perfil(self, perfil: Union[PerfilUsuario, str]) -> RegrasPerfil:
        return self._regras_perfil[PerfilUsuario.converter(perfil)]

    def listar_emprestimos_ativos_usuario(self, usuario_id: str) -> list[Emprestimo]:
        usuario = self.obter_usuario(usuario_id)
        return [
            emp
            for emp in self._emprestimos.values()
            if emp.esta_ativo and emp.usuario_id == usuario.usuario_id
        ]

    # -------------------------------------------------------------------------
    # Controle de Empréstimo e Devolução
    # -------------------------------------------------------------------------

    def realizar_emprestimo(
        self,
        usuario_id: str,
        isbn: str,
        data_emprestimo: Optional[date] = None,
    ) -> Emprestimo:
        data_efetiva = _validar_data(data_emprestimo, "data_emprestimo")
        usuario = self.obter_usuario(usuario_id)
        livro = self._obter_livro(isbn)

        self._validar_elegibilidade_emprestimo(usuario, livro)

        fila = self._filas_reserva[livro.isbn_normalizado]
        if fila and fila[0].usuario_id == usuario.usuario_id:
            reserva_prioritaria = fila.popleft()
            reserva_prioritaria.marcar_atendida()

        regras = self._regras_perfil[usuario.perfil]
        data_prevista = data_efetiva + timedelta(days=regras.prazo_dias)

        livro.decrementar_disponivel()
        emprestimo = Emprestimo(
            emprestimo_id=self._gerar_id_emprestimo(),
            isbn=livro.isbn,
            usuario_id=usuario.usuario_id,
            data_emprestimo=data_efetiva,
            data_prevista_devolucao=data_prevista,
        )
        self._emprestimos[emprestimo.emprestimo_id] = emprestimo
        return emprestimo

    def registrar_devolucao(
        self,
        emprestimo_id: str,
        data_devolucao: Optional[date] = None,
    ) -> Emprestimo:
        emp_id = _validar_texto_nao_vazio(emprestimo_id, "emprestimo_id")
        emprestimo = self._emprestimos.get(emp_id)
        if emprestimo is None:
            raise EntidadeNaoEncontradaError(f"Empréstimo '{emp_id}' não encontrado.")
        if not emprestimo.esta_ativo:
            raise EmprestimoJaEncerradoError(
                f"O empréstimo '{emp_id}' já foi devolvido anteriormente."
            )

        data_efetiva = _validar_data(data_devolucao, "data_devolucao")
        if data_efetiva < emprestimo.data_emprestimo:
            raise ValidacaoError(
                "A data de devolução não pode ser anterior à data do empréstimo."
            )

        dias_atraso = emprestimo.dias_em_atraso(data_efetiva)
        multa = self._politica_multa.calcular(dias_atraso)

        livro = self._obter_livro(emprestimo.isbn)
        usuario = self.obter_usuario(emprestimo.usuario_id)

        emprestimo.encerrar(data_devolucao=data_efetiva, multa=multa)
        livro.incrementar_disponivel()
        if multa > Decimal("0.00"):
            usuario.registrar_multa(
                valor=multa,
                emprestimo_id=emprestimo.emprestimo_id,
                dias_atraso=dias_atraso,
                data_registro=data_efetiva,
            )

        return emprestimo

    # -------------------------------------------------------------------------
    # Fila de Reserva
    # -------------------------------------------------------------------------

    def reservar_livro(
        self,
        usuario_id: str,
        isbn: str,
        data_reserva: Optional[datetime] = None,
    ) -> Reserva:
        instante = _validar_data_hora(data_reserva, "data_reserva")
        usuario = self.obter_usuario(usuario_id)
        livro = self._obter_livro(isbn)

        if self._usuario_possui_emprestimo_ativo_livro(usuario.usuario_id, livro.isbn_normalizado):
            raise ReservaInvalidaError(
                f"O usuário '{usuario.usuario_id}' já possui empréstimo ativo do livro '{livro.titulo}'."
            )

        fila = self._filas_reserva[livro.isbn_normalizado]
        if any(reserva.usuario_id == usuario.usuario_id for reserva in fila):
            raise ReservaInvalidaError(
                f"O usuário '{usuario.usuario_id}' já possui reserva ativa para o livro '{livro.titulo}'."
            )

        if livro.quantidade_disponivel > len(fila):
            raise ReservaInvalidaError(
                f"Há exemplares disponíveis de '{livro.titulo}' para empréstimo imediato; reserva não permitida."
            )

        reserva = Reserva(
            reserva_id=self._gerar_id_reserva(),
            isbn=livro.isbn,
            usuario_id=usuario.usuario_id,
            data_reserva=instante,
        )
        fila.append(reserva)
        self._reservas_por_id[reserva.reserva_id] = reserva
        return reserva

    def cancelar_reserva(self, reserva_id: str) -> Reserva:
        chave = _validar_texto_nao_vazio(reserva_id, "reserva_id")
        reserva = self._reservas_por_id.get(chave)
        if reserva is None:
            raise EntidadeNaoEncontradaError(f"Reserva '{chave}' não encontrada.")

        reserva.cancelar()
        fila = self._filas_reserva[_normalizar_isbn(reserva.isbn)]
        fila.remove(reserva)
        return reserva

    def consultar_fila_reservas(self, isbn: str) -> list[Reserva]:
        livro = self._obter_livro(isbn)
        return list(self._filas_reserva[livro.isbn_normalizado])

    # -------------------------------------------------------------------------
    # Consulta e Quitação de Multas
    # -------------------------------------------------------------------------

    def consultar_multas(self, usuario_id: str) -> ResumoMultasUsuario:
        usuario = self.obter_usuario(usuario_id)
        return ResumoMultasUsuario(
            usuario_id=usuario.usuario_id,
            saldo_pendente=usuario.multas_pendentes,
            bloqueado_para_emprestimo=usuario.multas_pendentes > self._limite_multa_bloqueio,
            historico=usuario.historico_multas,
        )

    def quitar_multas(
        self,
        usuario_id: str,
        valor: Optional[Union[Decimal, int, str]] = None,
        data_pagamento: Optional[date] = None,
    ) -> ComprovanteQuitacao:
        usuario = self.obter_usuario(usuario_id)
        return usuario.quitar_multa(valor=valor, data_pagamento=data_pagamento)

    # -------------------------------------------------------------------------
    # Métodos Auxiliares Internos
    # -------------------------------------------------------------------------

    def _obter_livro(self, isbn: str) -> Livro:
        chave = _normalizar_isbn(isbn)
        livro = self._livros.get(chave)
        if livro is None:
            raise EntidadeNaoEncontradaError(f"Livro com ISBN '{isbn}' não encontrado.")
        return livro

    def _validar_elegibilidade_emprestimo(self, usuario: Usuario, livro: Livro) -> None:
        if usuario.multas_pendentes > self._limite_multa_bloqueio:
            raise UsuarioComMultaPendenteError(
                f"Usuário '{usuario.usuario_id}' possui multa pendente de R$ {usuario.multas_pendentes}."
            )

        regras = self._regras_perfil[usuario.perfil]
        ativos = self._contar_emprestimos_ativos_usuario(usuario.usuario_id)
        if ativos >= regras.limite_emprestimos:
            raise LimiteEmprestimosError(
                f"Usuário '{usuario.usuario_id}' atingiu o limite de {regras.limite_emprestimos} "
                f"empréstimos simultâneos para o perfil '{usuario.perfil.value}'."
            )

        if not livro.esta_disponivel():
            raise LivroIndisponivelError(
                f"O livro '{livro.titulo}' não possui exemplares disponíveis no momento."
            )

        fila = self._filas_reserva[livro.isbn_normalizado]
        if fila and fila[0].usuario_id != usuario.usuario_id:
            if livro.quantidade_disponivel <= len(fila):
                raise PrioridadeReservaError(
                    f"O exemplar de '{livro.titulo}' está reservado prioritariamente para o "
                    f"primeiro usuário da fila ('{fila[0].usuario_id}')."
                )

    def _contar_emprestimos_ativos_usuario(self, usuario_id: str) -> int:
        return sum(
            1
            for emp in self._emprestimos.values()
            if emp.esta_ativo and emp.usuario_id == usuario_id
        )

    def _usuario_possui_emprestimo_ativo_livro(
        self, usuario_id: str, isbn_normalizado: str
    ) -> bool:
        return any(
            emp.esta_ativo
            and emp.usuario_id == usuario_id
            and _normalizar_isbn(emp.isbn) == isbn_normalizado
            for emp in self._emprestimos.values()
        )

    def _gerar_id_emprestimo(self) -> str:
        self._sequencia_emprestimo += 1
        return f"EMP-{self._sequencia_emprestimo:04d}"

    def _gerar_id_reserva(self) -> str:
        self._sequencia_reserva += 1
        return f"RES-{self._sequencia_reserva:04d}"


# =============================================================================
# Demonstração Executável dos Fluxos Principais
# =============================================================================

if __name__ == "__main__":
    biblioteca = Biblioteca()

    # 1. Cadastro de livros e prevenção de duplicidade de ISBN
    livro1 = biblioteca.cadastrar_livro(
        isbn="978-85-359-0277-8",
        titulo="Clean Code",
        autor="Robert C. Martin",
        ano_publicacao=2008,
        quantidade_exemplares=1,
    )
    livro2 = biblioteca.cadastrar_livro(
        isbn="978-0-13-468599-1",
        titulo="Effective Java",
        autor="Joshua Bloch",
        ano_publicacao=2018,
        quantidade_exemplares=2,
    )
    assert biblioteca.consultar_livro_por_isbn("9788535902778") is livro1
    assert len(biblioteca.consultar_livros_por_autor("Martin")) == 1
    assert len(biblioteca.consultar_livros_por_titulo("effective")) == 1

    # 2. Cadastro de usuários com diferentes perfis
    ana = biblioteca.cadastrar_usuario("u1", "Ana Silva", PerfilUsuario.ESTUDANTE)
    bruno = biblioteca.cadastrar_usuario("u2", "Bruno Costa", "professor")
    carla = biblioteca.cadastrar_usuario("u3", "Carla Dias", PerfilUsuario.COMUNIDADE)

    # 3. Empréstimo e fila de reserva FIFO
    data_inicio = date(2026, 3, 1)
    emp_ana = biblioteca.realizar_emprestimo("u1", "978-85-359-0277-8", data_emprestimo=data_inicio)
    assert livro1.quantidade_disponivel == 0

    # Bruno e Carla entram na fila de reserva; Ana não pode reservar livro já emprestado a ela
    res_bruno = biblioteca.reservar_livro("u2", "978-85-359-0277-8")
    res_carla = biblioteca.reservar_livro("u3", "978-85-359-0277-8")
    assert [r.usuario_id for r in biblioteca.consultar_fila_reservas("978-85-359-0277-8")] == [
        "u2",
        "u3",
    ]

    # 4. Devolução com atraso de 18 dias (prazo estudante = 14 dias -> prevista 15/03/2026)
    # Faixas: 5*2,00 (10,00) + 10*4,00 (40,00) + 3*7,00 (21,00) = R$ 71,00
    data_devolucao = date(2026, 4, 2)
    biblioteca.registrar_devolucao(emp_ana.emprestimo_id, data_devolucao=data_devolucao)
    assert emp_ana.multa_aplicada == Decimal("71.00")
    assert biblioteca.consultar_multas("u1").saldo_pendente == Decimal("71.00")
    assert biblioteca.consultar_multas("u1").bloqueado_para_emprestimo is True

    # Carla (2ª da fila) não pode pegar o livro antes de Bruno (1º da fila)
    try:
        biblioteca.realizar_emprestimo("u3", "978-85-359-0277-8", data_emprestimo=data_devolucao)
        raise AssertionError("Deveria bloquear empréstimo sem prioridade na fila.")
    except PrioridadeReservaError:
        pass

    # Bruno (1º da fila) efetua o empréstimo e sua reserva é atendida
    emp_bruno = biblioteca.realizar_emprestimo(
        "u2", "978-85-359-0277-8", data_emprestimo=data_devolucao
    )
    assert res_bruno.status == StatusReserva.ATENDIDA
    assert [r.usuario_id for r in biblioteca.consultar_fila_reservas("978-85-359-0277-8")] == [
        "u3"
    ]

    # Carla cancela sua reserva
    biblioteca.cancelar_reserva(res_carla.reserva_id)
    assert res_carla.status == StatusReserva.CANCELADA
    assert biblioteca.consultar_fila_reservas("978-85-359-0277-8") == []

    # 5. Ana tenta novo empréstimo bloqueado por multa, quita a multa e consegue emprestar
    try:
        biblioteca.realizar_emprestimo("u1", "978-0-13-468599-1", data_emprestimo=data_devolucao)
        raise AssertionError("Deveria bloquear usuário com multa pendente.")
    except UsuarioComMultaPendenteError:
        pass

    comprovante = biblioteca.quitar_multas("u1", data_pagamento=data_devolucao)
    assert comprovante.valor_pago == Decimal("71.00")
    assert comprovante.saldo_restante == Decimal("0.00")

    emp_ana_2 = biblioteca.realizar_emprestimo(
        "u1", "978-0-13-468599-1", data_emprestimo=data_devolucao
    )
    assert emp_ana_2.esta_ativo is True

    print("Todos os cenários do sistema de Gestão de Biblioteca foram validados com sucesso.")
