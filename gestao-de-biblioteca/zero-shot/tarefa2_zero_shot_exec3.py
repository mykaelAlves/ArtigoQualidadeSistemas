from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
import math
import re
from typing import Any, Optional, Sequence, Union
import unicodedata


CENTAVO = Decimal("0.01")


class BibliotecaError(Exception):
    """Exceção base para erros do sistema de gestão de biblioteca."""


class ValidacaoError(BibliotecaError):
    """Lançada quando dados de entrada ou parâmetros são inválidos."""


class RegistroDuplicadoError(BibliotecaError):
    """Lançada ao tentar cadastrar identificador ou ISBN já existente."""


class RegistroNaoEncontradoError(BibliotecaError):
    """Lançada quando livro, usuário, empréstimo ou reserva não é encontrado."""


class RegraEmprestimoError(BibliotecaError):
    """Lançada quando uma regra de negócio de empréstimo ou devolução é violada."""


class LivroIndisponivelError(RegraEmprestimoError):
    """Lançada quando não há exemplares disponíveis para empréstimo."""


class LimiteEmprestimosError(RegraEmprestimoError):
    """Lançada quando o usuário atinge o limite de empréstimos do seu perfil."""


class MultaPendenteError(RegraEmprestimoError):
    """Lançada quando o usuário possui multas pendentes que bloqueiam empréstimos."""


class ReservaPrioridadeError(RegraEmprestimoError):
    """Lançada quando outro usuário tenta emprestar livro reservado para o primeiro da fila."""


class RegraReservaError(BibliotecaError):
    """Lançada quando uma regra de negócio da fila de reservas é violada."""


class RegraMultaError(BibliotecaError):
    """Lançada quando uma regra de negócio de multas é violada."""


def _validar_texto_obrigatorio(valor: Any, nome_campo: str) -> str:
    if not isinstance(valor, str):
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser uma string.")
    texto = valor.strip()
    if not texto:
        raise ValidacaoError(f"O campo '{nome_campo}' não pode estar vazio.")
    return texto


def _validar_inteiro(
    valor: Any,
    nome_campo: str,
    *,
    minimo: Optional[int] = None,
    maximo: Optional[int] = None,
) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser um número inteiro.")
    if minimo is not None and valor < minimo:
        raise ValidacaoError(
            f"O campo '{nome_campo}' deve ser maior ou igual a {minimo}."
        )
    if maximo is not None and valor > maximo:
        raise ValidacaoError(
            f"O campo '{nome_campo}' deve ser menor ou igual a {maximo}."
        )
    return valor


def _para_decimal(
    valor: Any,
    nome_campo: str,
    *,
    permitir_negativo: bool = False,
) -> Decimal:
    if isinstance(valor, bool):
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser um valor numérico.")

    try:
        if isinstance(valor, Decimal):
            numero = valor
        elif isinstance(valor, int):
            numero = Decimal(valor)
        elif isinstance(valor, float):
            if not math.isfinite(valor):
                raise ValidacaoError(
                    f"O campo '{nome_campo}' deve ser um número finito."
                )
            numero = Decimal(str(valor))
        elif isinstance(valor, str):
            texto = valor.strip()
            if not texto:
                raise ValidacaoError(
                    f"O campo '{nome_campo}' não pode estar vazio."
                )
            numero = Decimal(texto)
        else:
            raise ValidacaoError(
                f"O campo '{nome_campo}' deve ser um valor monetário válido."
            )
    except InvalidOperation as exc:
        raise ValidacaoError(
            f"O campo '{nome_campo}' possui formato numérico inválido."
        ) from exc

    if not numero.is_finite():
        raise ValidacaoError(f"O campo '{nome_campo}' deve ser um número finito.")

    quantizado = numero.quantize(CENTAVO, rounding=ROUND_HALF_UP)
    if not permitir_negativo and quantizado < Decimal("0.00"):
        raise ValidacaoError(f"O campo '{nome_campo}' não pode ser negativo.")
    return quantizado


def _para_data(valor: Optional[Union[date, datetime]], nome_campo: str) -> date:
    if valor is None:
        return date.today()
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    raise ValidacaoError(f"O campo '{nome_campo}' deve ser uma data válida.")


def _normalizar_isbn(isbn: str) -> str:
    texto = _validar_texto_obrigatorio(isbn, "isbn")
    normalizado = re.sub(r"[\s-]+", "", texto).upper()
    if not normalizado:
        raise ValidacaoError("O ISBN informado é inválido.")
    return normalizado


def _normalizar_texto_busca(texto: str) -> str:
    decomposicao = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(
        ch for ch in decomposicao if not unicodedata.combining(ch)
    )
    return sem_acentos.casefold().strip()


class PerfilUsuario(Enum):
    """Perfis padrão de usuário com limite de empréstimos simultâneos e prazo em dias."""

    ESTUDANTE = ("estudante", 3, 14)
    PROFESSOR = ("professor", 5, 30)
    COMUNIDADE = ("comunidade", 2, 7)

    def __init__(
        self,
        rotulo: str,
        limite_emprestimos: int,
        prazo_dias: int,
    ) -> None:
        self.rotulo = rotulo
        self.limite_emprestimos = limite_emprestimos
        self.prazo_dias = prazo_dias


@dataclass(frozen=True)
class PoliticaPerfil:
    """Define as regras de empréstimo associadas a um perfil de usuário."""

    nome: str
    limite_emprestimos: int
    prazo_dias: int

    def __post_init__(self) -> None:
        nome_validado = _validar_texto_obrigatorio(self.nome, "nome").casefold()
        limite = _validar_inteiro(
            self.limite_emprestimos, "limite_emprestimos", minimo=1
        )
        prazo = _validar_inteiro(self.prazo_dias, "prazo_dias", minimo=1)
        object.__setattr__(self, "nome", nome_validado)
        object.__setattr__(self, "limite_emprestimos", limite)
        object.__setattr__(self, "prazo_dias", prazo)


class StatusEmprestimo(Enum):
    """Estados possíveis de um empréstimo."""

    ATIVO = "ativo"
    DEVOLVIDO = "devolvido"


class StatusReserva(Enum):
    """Estados possíveis de uma reserva na fila FIFO."""

    ATIVA = "ativa"
    ATENDIDA = "atendida"
    CANCELADA = "cancelada"


@dataclass(frozen=True)
class FaixaMulta:
    """Faixa de cálculo diário para multa progressiva por atraso."""

    ate_dia: Optional[int]
    valor_diario: Decimal

    def __post_init__(self) -> None:
        if self.ate_dia is not None:
            ate_dia_validado = _validar_inteiro(self.ate_dia, "ate_dia", minimo=1)
            object.__setattr__(self, "ate_dia", ate_dia_validado)
        valor = _para_decimal(self.valor_diario, "valor_diario")
        object.__setattr__(self, "valor_diario", valor)


class CalculadoraMultaProgressiva:
    """Calcula multas de atraso de forma progressiva por faixas crescentes de dias."""

    FAIXAS_PADRAO: tuple[FaixaMulta, ...] = (
        FaixaMulta(ate_dia=5, valor_diario=Decimal("1.50")),
        FaixaMulta(ate_dia=15, valor_diario=Decimal("3.00")),
        FaixaMulta(ate_dia=None, valor_diario=Decimal("5.00")),
    )
    TETO_PADRAO: Decimal = Decimal("150.00")

    def __init__(
        self,
        faixas: Optional[Sequence[FaixaMulta]] = None,
        teto_maximo: Optional[Union[Decimal, int, float, str]] = TETO_PADRAO,
    ) -> None:
        faixas_utilizadas = tuple(faixas) if faixas is not None else self.FAIXAS_PADRAO
        if not faixas_utilizadas:
            raise ValidacaoError("É necessário informar ao menos uma faixa de multa.")

        dia_anterior = 0
        for indice, faixa in enumerate(faixas_utilizadas):
            if not isinstance(faixa, FaixaMulta):
                raise ValidacaoError("Todas as faixas devem ser instâncias de FaixaMulta.")
            ultima_faixa = indice == len(faixas_utilizadas) - 1
            if faixa.ate_dia is None:
                if not ultima_faixa:
                    raise ValidacaoError(
                        "Apenas a última faixa pode ter ate_dia=None."
                    )
            else:
                if faixa.ate_dia <= dia_anterior:
                    raise ValidacaoError(
                        "Os limites de dias das faixas devem ser estritamente crescentes."
                    )
                if ultima_faixa:
                    raise ValidacaoError(
                        "A última faixa deve possuir ate_dia=None para cobrir atrasos longos."
                    )
                dia_anterior = faixa.ate_dia

        self._faixas: tuple[FaixaMulta, ...] = faixas_utilizadas
        self._teto_maximo: Optional[Decimal] = (
            _para_decimal(teto_maximo, "teto_maximo")
            if teto_maximo is not None
            else None
        )

    @property
    def faixas(self) -> tuple[FaixaMulta, ...]:
        return self._faixas

    @property
    def teto_maximo(self) -> Optional[Decimal]:
        return self._teto_maximo

    def calcular(self, dias_atraso: int) -> Decimal:
        dias = _validar_inteiro(dias_atraso, "dias_atraso", minimo=0)
        if dias == 0:
            return Decimal("0.00")

        total = Decimal("0.00")
        dia_anterior = 0

        for faixa in self._faixas:
            if dias <= dia_anterior:
                break
            if faixa.ate_dia is None:
                dias_na_faixa = dias - dia_anterior
            else:
                limite_superior = min(dias, faixa.ate_dia)
                dias_na_faixa = max(0, limite_superior - dia_anterior)
                dia_anterior = faixa.ate_dia
            total += Decimal(dias_na_faixa) * faixa.valor_diario

        if self._teto_maximo is not None:
            total = min(total, self._teto_maximo)

        return total.quantize(CENTAVO, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class RegistroPagamentoMulta:
    """Representa um comprovante de quitação parcial ou total de multas."""

    usuario_id: str
    valor_pago: Decimal
    saldo_anterior: Decimal
    saldo_restante: Decimal
    data_pagamento: date


class Livro:
    """Representa um título do acervo da biblioteca e seu controle de exemplares."""

    def __init__(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> None:
        self._isbn = _validar_texto_obrigatorio(isbn, "isbn")
        self._isbn_normalizado = _normalizar_isbn(self._isbn)
        self._titulo = _validar_texto_obrigatorio(titulo, "titulo")
        self._autor = _validar_texto_obrigatorio(autor, "autor")
        self._ano_publicacao = _validar_inteiro(
            ano_publicacao, "ano_publicacao", minimo=1, maximo=9999
        )
        self._quantidade_total = _validar_inteiro(
            quantidade_exemplares, "quantidade_exemplares", minimo=1
        )
        self._exemplares_disponiveis = self._quantidade_total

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
    def exemplares_disponiveis(self) -> int:
        return self._exemplares_disponiveis

    @property
    def exemplares_emprestados(self) -> int:
        return self._quantidade_total - self._exemplares_disponiveis

    @property
    def disponivel(self) -> bool:
        return self._exemplares_disponiveis > 0

    def adicionar_exemplares(self, quantidade: int) -> None:
        qtd = _validar_inteiro(quantidade, "quantidade", minimo=1)
        self._quantidade_total += qtd
        self._exemplares_disponiveis += qtd

    def baixar_exemplar(self) -> None:
        if self._exemplares_disponiveis <= 0:
            raise LivroIndisponivelError(
                f"Não há exemplares disponíveis do livro '{self._titulo}' (ISBN {self._isbn})."
            )
        self._exemplares_disponiveis -= 1

    def repor_exemplar(self) -> None:
        if self._exemplares_disponiveis >= self._quantidade_total:
            raise RegraEmprestimoError(
                f"Todos os exemplares do livro '{self._titulo}' já estão no acervo."
            )
        self._exemplares_disponiveis += 1

    def __repr__(self) -> str:
        return (
            f"Livro(isbn={self._isbn!r}, titulo={self._titulo!r}, "
            f"autor={self._autor!r}, ano={self._ano_publicacao}, "
            f"disponiveis={self._exemplares_disponiveis}/{self._quantidade_total})"
        )


class Usuario:
    """Representa um usuário cadastrado na biblioteca e seu saldo de multas."""

    def __init__(
        self,
        identificador: str,
        nome: str,
        politica_perfil: PoliticaPerfil,
    ) -> None:
        self._identificador = _validar_texto_obrigatorio(identificador, "identificador")
        self._nome = _validar_texto_obrigatorio(nome, "nome")
        if not isinstance(politica_perfil, PoliticaPerfil):
            raise ValidacaoError("politica_perfil deve ser uma instância de PoliticaPerfil.")
        self._politica_perfil = politica_perfil
        self._multas_pendentes = Decimal("0.00")
        self._total_multas_pagas = Decimal("0.00")
        self._historico_pagamentos: list[RegistroPagamentoMulta] = []

    @property
    def identificador(self) -> str:
        return self._identificador

    @property
    def nome(self) -> str:
        return self._nome

    @property
    def politica_perfil(self) -> PoliticaPerfil:
        return self._politica_perfil

    @property
    def perfil(self) -> str:
        return self._politica_perfil.nome

    @property
    def limite_emprestimos(self) -> int:
        return self._politica_perfil.limite_emprestimos

    @property
    def prazo_emprestimo_dias(self) -> int:
        return self._politica_perfil.prazo_dias

    @property
    def multas_pendentes(self) -> Decimal:
        return self._multas_pendentes

    @property
    def total_multas_pagas(self) -> Decimal:
        return self._total_multas_pagas

    @property
    def historico_pagamentos(self) -> tuple[RegistroPagamentoMulta, ...]:
        return tuple(self._historico_pagamentos)

    def possui_multa_bloqueante(
        self, limite_bloqueio: Decimal = Decimal("0.00")
    ) -> bool:
        return self._multas_pendentes > limite_bloqueio

    def adicionar_multa(self, valor: Union[Decimal, int, float, str]) -> Decimal:
        valor_multa = _para_decimal(valor, "valor_multa")
        self._multas_pendentes = (self._multas_pendentes + valor_multa).quantize(
            CENTAVO, rounding=ROUND_HALF_UP
        )
        return self._multas_pendentes

    def quitar_multa(
        self,
        valor: Optional[Union[Decimal, int, float, str]] = None,
        data_pagamento: Optional[Union[date, datetime]] = None,
    ) -> RegistroPagamentoMulta:
        data_efetiva = _para_data(data_pagamento, "data_pagamento")
        saldo_anterior = self._multas_pendentes

        if valor is None:
            valor_pago = saldo_anterior
        else:
            valor_pago = _para_decimal(valor, "valor_pagamento")
            if valor_pago <= Decimal("0.00"):
                raise ValidacaoError("O valor para quitação deve ser maior que zero.")
            if valor_pago > saldo_anterior:
                raise RegraMultaError(
                    f"Valor informado (R$ {valor_pago}) excede as multas pendentes "
                    f"(R$ {saldo_anterior}) do usuário '{self._identificador}'."
                )

        self._multas_pendentes = (saldo_anterior - valor_pago).quantize(
            CENTAVO, rounding=ROUND_HALF_UP
        )
        self._total_multas_pagas = (self._total_multas_pagas + valor_pago).quantize(
            CENTAVO, rounding=ROUND_HALF_UP
        )
        registro = RegistroPagamentoMulta(
            usuario_id=self._identificador,
            valor_pago=valor_pago,
            saldo_anterior=saldo_anterior,
            saldo_restante=self._multas_pendentes,
            data_pagamento=data_efetiva,
        )
        if valor_pago > Decimal("0.00"):
            self._historico_pagamentos.append(registro)
        return registro

    def __repr__(self) -> str:
        return (
            f"Usuario(id={self._identificador!r}, nome={self._nome!r}, "
            f"perfil={self.perfil!r}, multas_pendentes={self._multas_pendentes})"
        )


class Emprestimo:
    """Representa um registro de empréstimo de exemplar para um usuário."""

    def __init__(
        self,
        emprestimo_id: str,
        usuario_id: str,
        isbn: str,
        data_emprestimo: date,
        data_prevista_devolucao: date,
    ) -> None:
        self._id = _validar_texto_obrigatorio(emprestimo_id, "emprestimo_id")
        self._usuario_id = _validar_texto_obrigatorio(usuario_id, "usuario_id")
        self._isbn = _validar_texto_obrigatorio(isbn, "isbn")
        self._data_emprestimo = _para_data(data_emprestimo, "data_emprestimo")
        self._data_prevista_devolucao = _para_data(
            data_prevista_devolucao, "data_prevista_devolucao"
        )
        if self._data_prevista_devolucao < self._data_emprestimo:
            raise ValidacaoError(
                "A data prevista de devolução não pode ser anterior ao empréstimo."
            )
        self._data_devolucao_efetiva: Optional[date] = None
        self._dias_atraso: int = 0
        self._multa_aplicada: Decimal = Decimal("0.00")
        self._status: StatusEmprestimo = StatusEmprestimo.ATIVO

    @property
    def id(self) -> str:
        return self._id

    @property
    def usuario_id(self) -> str:
        return self._usuario_id

    @property
    def isbn(self) -> str:
        return self._isbn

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
    def dias_atraso(self) -> int:
        return self._dias_atraso

    @property
    def multa_aplicada(self) -> Decimal:
        return self._multa_aplicada

    @property
    def status(self) -> StatusEmprestimo:
        return self._status

    @property
    def ativo(self) -> bool:
        return self._status == StatusEmprestimo.ATIVO

    def calcular_dias_atraso(
        self, data_referencia: Optional[Union[date, datetime]] = None
    ) -> int:
        referencia = _para_data(data_referencia, "data_referencia")
        if referencia < self._data_emprestimo:
            raise ValidacaoError(
                "A data de referência não pode ser anterior à data do empréstimo."
            )
        return max(0, (referencia - self._data_prevista_devolucao).days)

    def encerrar(
        self,
        data_devolucao: date,
        dias_atraso: int,
        multa_aplicada: Decimal,
    ) -> None:
        if not self.ativo:
            raise RegraEmprestimoError(f"O empréstimo '{self._id}' já foi encerrado.")
        data_efetiva = _para_data(data_devolucao, "data_devolucao")
        if data_efetiva < self._data_emprestimo:
            raise ValidacaoError(
                "A data de devolução não pode ser anterior à data do empréstimo."
            )
        self._data_devolucao_efetiva = data_efetiva
        self._dias_atraso = _validar_inteiro(dias_atraso, "dias_atraso", minimo=0)
        self._multa_aplicada = _para_decimal(multa_aplicada, "multa_aplicada")
        self._status = StatusEmprestimo.DEVOLVIDO

    def __repr__(self) -> str:
        return (
            f"Emprestimo(id={self._id!r}, usuario_id={self._usuario_id!r}, "
            f"isbn={self._isbn!r}, status={self._status.value!r}, "
            f"prevista={self._data_prevista_devolucao}, multa={self._multa_aplicada})"
        )


class Reserva:
    """Representa uma reserva de usuário na fila FIFO de um livro."""

    def __init__(
        self,
        reserva_id: str,
        usuario_id: str,
        isbn: str,
        data_reserva: date,
        ordem_chegada: int,
    ) -> None:
        self._id = _validar_texto_obrigatorio(reserva_id, "reserva_id")
        self._usuario_id = _validar_texto_obrigatorio(usuario_id, "usuario_id")
        self._isbn = _validar_texto_obrigatorio(isbn, "isbn")
        self._data_reserva = _para_data(data_reserva, "data_reserva")
        self._ordem_chegada = _validar_inteiro(ordem_chegada, "ordem_chegada", minimo=1)
        self._status = StatusReserva.ATIVA
        self._data_encerramento: Optional[date] = None

    @property
    def id(self) -> str:
        return self._id

    @property
    def usuario_id(self) -> str:
        return self._usuario_id

    @property
    def isbn(self) -> str:
        return self._isbn

    @property
    def data_reserva(self) -> date:
        return self._data_reserva

    @property
    def ordem_chegada(self) -> int:
        return self._ordem_chegada

    @property
    def status(self) -> StatusReserva:
        return self._status

    @property
    def data_encerramento(self) -> Optional[date]:
        return self._data_encerramento

    @property
    def ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    def marcar_atendida(self, data_atendimento: Optional[Union[date, datetime]] = None) -> None:
        if not self.ativa:
            raise RegraReservaError(f"A reserva '{self._id}' não está mais ativa.")
        self._status = StatusReserva.ATENDIDA
        self._data_encerramento = _para_data(data_atendimento, "data_atendimento")

    def cancelar(self, data_cancelamento: Optional[Union[date, datetime]] = None) -> None:
        if not self.ativa:
            raise RegraReservaError(f"A reserva '{self._id}' não está mais ativa.")
        self._status = StatusReserva.CANCELADA
        self._data_encerramento = _para_data(data_cancelamento, "data_cancelamento")

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._id!r}, usuario_id={self._usuario_id!r}, "
            f"isbn={self._isbn!r}, ordem={self._ordem_chegada}, "
            f"status={self._status.value!r})"
        )


class Biblioteca:
    """Fachada principal do sistema de gestão de biblioteca."""

    def __init__(
        self,
        calculadora_multa: Optional[CalculadoraMultaProgressiva] = None,
        limite_multa_bloqueio: Union[Decimal, int, float, str] = Decimal("0.00"),
    ) -> None:
        self._calculadora_multa = (
            calculadora_multa
            if calculadora_multa is not None
            else CalculadoraMultaProgressiva()
        )
        self._limite_multa_bloqueio = _para_decimal(
            limite_multa_bloqueio, "limite_multa_bloqueio"
        )
        self._perfis: dict[str, PoliticaPerfil] = {
            perfil.rotulo: PoliticaPerfil(
                nome=perfil.rotulo,
                limite_emprestimos=perfil.limite_emprestimos,
                prazo_dias=perfil.prazo_dias,
            )
            for perfil in PerfilUsuario
        }
        self._livros: dict[str, Livro] = {}
        self._usuarios: dict[str, Usuario] = {}
        self._emprestimos: dict[str, Emprestimo] = {}
        self._filas_reservas: dict[str, deque[Reserva]] = {}
        self._reservas: dict[str, Reserva] = {}
        self._seq_emprestimo = 0
        self._seq_reserva = 0

    # --- Perfis e Políticas ---

    def configurar_perfil(
        self,
        nome: Union[PerfilUsuario, str],
        limite_emprestimos: int,
        prazo_dias: int,
    ) -> PoliticaPerfil:
        chave = (
            nome.rotulo
            if isinstance(nome, PerfilUsuario)
            else _validar_texto_obrigatorio(nome, "nome").casefold()
        )
        politica = PoliticaPerfil(
            nome=chave,
            limite_emprestimos=limite_emprestimos,
            prazo_dias=prazo_dias,
        )
        self._perfis[politica.nome] = politica
        return politica

    def obter_politica_perfil(self, perfil: Union[PerfilUsuario, str]) -> PoliticaPerfil:
        chave = (
            perfil.rotulo
            if isinstance(perfil, PerfilUsuario)
            else _validar_texto_obrigatorio(perfil, "perfil").casefold()
        )
        politica = self._perfis.get(chave)
        if politica is None:
            perfis_disponiveis = ", ".join(sorted(self._perfis))
            raise ValidacaoError(
                f"Perfil '{chave}' inválido. Perfis disponíveis: {perfis_disponiveis}."
            )
        return politica

    # --- Cadastro e Consulta de Livros ---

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
            raise RegistroDuplicadoError(
                f"Já existe um livro cadastrado com o ISBN '{livro.isbn}'."
            )
        self._livros[livro.isbn_normalizado] = livro
        self._filas_reservas[livro.isbn_normalizado] = deque()
        return livro

    def adicionar_exemplares(self, isbn: str, quantidade: int) -> Livro:
        livro = self._obter_livro_obrigatorio(isbn)
        livro.adicionar_exemplares(quantidade)
        return livro

    def consultar_livro_por_isbn(self, isbn: str) -> Optional[Livro]:
        if not isinstance(isbn, str) or not isbn.strip():
            return None
        chave = re.sub(r"[\s-]+", "", isbn.strip()).upper()
        if not chave:
            return None
        return self._livros.get(chave)

    def consultar_livros_por_titulo(self, titulo: str) -> list[Livro]:
        if not isinstance(titulo, str):
            raise ValidacaoError("O termo de busca por título deve ser uma string.")
        termo = _normalizar_texto_busca(titulo)
        if not termo:
            return []
        return [
            livro
            for livro in self._livros.values()
            if termo in _normalizar_texto_busca(livro.titulo)
        ]

    def consultar_livros_por_autor(self, autor: str) -> list[Livro]:
        if not isinstance(autor, str):
            raise ValidacaoError("O termo de busca por autor deve ser uma string.")
        termo = _normalizar_texto_busca(autor)
        if not termo:
            return []
        return [
            livro
            for livro in self._livros.values()
            if termo in _normalizar_texto_busca(livro.autor)
        ]

    def consultar_livros(
        self,
        *,
        isbn: Optional[str] = None,
        titulo: Optional[str] = None,
        autor: Optional[str] = None,
    ) -> list[Livro]:
        resultados = list(self._livros.values())
        if isbn is not None:
            chave = _normalizar_isbn(isbn)
            resultados = [
                livro for livro in resultados if livro.isbn_normalizado == chave
            ]
        if titulo is not None:
            termo_titulo = _normalizar_texto_busca(
                _validar_texto_obrigatorio(titulo, "titulo")
            )
            resultados = [
                livro
                for livro in resultados
                if termo_titulo in _normalizar_texto_busca(livro.titulo)
            ]
        if autor is not None:
            termo_autor = _normalizar_texto_busca(
                _validar_texto_obrigatorio(autor, "autor")
            )
            resultados = [
                livro
                for livro in resultados
                if termo_autor in _normalizar_texto_busca(livro.autor)
            ]
        return resultados

    def listar_livros(self) -> list[Livro]:
        return list(self._livros.values())

    # --- Cadastro e Consulta de Usuários ---

    def cadastrar_usuario(
        self,
        identificador: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> Usuario:
        uid = _validar_texto_obrigatorio(identificador, "identificador")
        if uid in self._usuarios:
            raise RegistroDuplicadoError(
                f"Já existe um usuário cadastrado com o identificador '{uid}'."
            )
        politica = self.obter_politica_perfil(perfil)
        usuario = Usuario(identificador=uid, nome=nome, politica_perfil=politica)
        self._usuarios[uid] = usuario
        return usuario

    def obter_usuario(self, usuario_id: str) -> Usuario:
        uid = _validar_texto_obrigatorio(usuario_id, "usuario_id")
        usuario = self._usuarios.get(uid)
        if usuario is None:
            raise RegistroNaoEncontradoError(
                f"Usuário '{uid}' não encontrado no cadastro."
            )
        return usuario

    def listar_usuarios(self) -> list[Usuario]:
        return list(self._usuarios.values())

    # --- Controle de Empréstimo e Devolução ---

    def registrar_emprestimo(
        self,
        usuario_id: str,
        isbn: str,
        data_emprestimo: Optional[Union[date, datetime]] = None,
    ) -> Emprestimo:
        usuario = self.obter_usuario(usuario_id)
        livro = self._obter_livro_obrigatorio(isbn)
        data_efetiva = _para_data(data_emprestimo, "data_emprestimo")

        if usuario.possui_multa_bloqueante(self._limite_multa_bloqueio):
            raise MultaPendenteError(
                f"Usuário '{usuario.identificador}' possui multas pendentes "
                f"(R$ {usuario.multas_pendentes}) que bloqueiam novos empréstimos."
            )

        emprestimos_ativos = self.listar_emprestimos_ativos(usuario.identificador)
        if len(emprestimos_ativos) >= usuario.limite_emprestimos:
            raise LimiteEmprestimosError(
                f"Usuário '{usuario.identificador}' atingiu o limite de "
                f"{usuario.limite_emprestimos} empréstimo(s) simultâneo(s) do perfil "
                f"'{usuario.perfil}'."
            )

        if not livro.disponivel:
            raise LivroIndisponivelError(
                f"Não há exemplares disponíveis do livro '{livro.titulo}' (ISBN {livro.isbn})."
            )

        fila = self._filas_reservas[livro.isbn_normalizado]
        exemplares_livres = self._calcular_exemplares_livres(livro, fila)
        reserva_usuario = self._buscar_reserva_ativa_na_fila(
            usuario.identificador, fila
        )

        if fila:
            primeiro_usuario_id = fila[0].usuario_id
            if usuario.identificador != primeiro_usuario_id and exemplares_livres == 0:
                raise ReservaPrioridadeError(
                    f"O livro '{livro.titulo}' possui fila de reserva ativa; "
                    f"apenas o primeiro usuário da fila ('{primeiro_usuario_id}') "
                    "tem prioridade para efetuar o empréstimo."
                )

        livro.baixar_exemplar()
        if reserva_usuario is not None:
            if fila and fila[0].id == reserva_usuario.id:
                fila.popleft()
            else:
                fila.remove(reserva_usuario)
            reserva_usuario.marcar_atendida(data_efetiva)

        self._seq_emprestimo += 1
        emprestimo_id = f"EMP-{self._seq_emprestimo:06d}"
        data_prevista = data_efetiva + timedelta(days=usuario.prazo_emprestimo_dias)
        emprestimo = Emprestimo(
            emprestimo_id=emprestimo_id,
            usuario_id=usuario.identificador,
            isbn=livro.isbn,
            data_emprestimo=data_efetiva,
            data_prevista_devolucao=data_prevista,
        )
        self._emprestimos[emprestimo.id] = emprestimo
        return emprestimo

    def registrar_devolucao(
        self,
        emprestimo_id: str,
        data_devolucao: Optional[Union[date, datetime]] = None,
    ) -> Emprestimo:
        emprestimo = self.obter_emprestimo(emprestimo_id)
        if not emprestimo.ativo:
            raise RegraEmprestimoError(
                f"O empréstimo '{emprestimo.id}' já foi devolvido em "
                f"{emprestimo.data_devolucao_efetiva}."
            )

        data_efetiva = _para_data(data_devolucao, "data_devolucao")
        dias_atraso = emprestimo.calcular_dias_atraso(data_efetiva)
        multa = self._calculadora_multa.calcular(dias_atraso)

        livro = self._obter_livro_obrigatorio(emprestimo.isbn)
        usuario = self.obter_usuario(emprestimo.usuario_id)

        emprestimo.encerrar(
            data_devolucao=data_efetiva,
            dias_atraso=dias_atraso,
            multa_aplicada=multa,
        )
        livro.repor_exemplar()
        if multa > Decimal("0.00"):
            usuario.adicionar_multa(multa)

        return emprestimo

    def devolver_livro(
        self,
        usuario_id: str,
        isbn: str,
        data_devolucao: Optional[Union[date, datetime]] = None,
    ) -> Emprestimo:
        uid = self.obter_usuario(usuario_id).identificador
        livro = self._obter_livro_obrigatorio(isbn)
        for emprestimo in self._emprestimos.values():
            if (
                emprestimo.ativo
                and emprestimo.usuario_id == uid
                and _normalizar_isbn(emprestimo.isbn) == livro.isbn_normalizado
            ):
                return self.registrar_devolucao(emprestimo.id, data_devolucao)

        raise RegistroNaoEncontradoError(
            f"Nenhum empréstimo ativo encontrado para o usuário '{uid}' "
            f"e o livro '{livro.isbn}'."
        )

    def obter_emprestimo(self, emprestimo_id: str) -> Emprestimo:
        eid = _validar_texto_obrigatorio(emprestimo_id, "emprestimo_id")
        emprestimo = self._emprestimos.get(eid)
        if emprestimo is None:
            raise RegistroNaoEncontradoError(f"Empréstimo '{eid}' não encontrado.")
        return emprestimo

    def listar_emprestimos_ativos(
        self, usuario_id: Optional[str] = None
    ) -> list[Emprestimo]:
        if usuario_id is not None:
            uid = self.obter_usuario(usuario_id).identificador
            return [
                emp
                for emp in self._emprestimos.values()
                if emp.ativo and emp.usuario_id == uid
            ]
        return [emp for emp in self._emprestimos.values() if emp.ativo]

    def listar_emprestimos_usuario(self, usuario_id: str) -> list[Emprestimo]:
        uid = self.obter_usuario(usuario_id).identificador
        return [
            emp for emp in self._emprestimos.values() if emp.usuario_id == uid
        ]

    def listar_historico_emprestimos(self) -> list[Emprestimo]:
        return list(self._emprestimos.values())

    # --- Fila de Reserva (FIFO) ---

    def reservar_livro(
        self,
        usuario_id: str,
        isbn: str,
        data_reserva: Optional[Union[date, datetime]] = None,
    ) -> Reserva:
        usuario = self.obter_usuario(usuario_id)
        livro = self._obter_livro_obrigatorio(isbn)
        data_efetiva = _para_data(data_reserva, "data_reserva")
        fila = self._filas_reservas[livro.isbn_normalizado]

        if self._usuario_possui_emprestimo_ativo(
            usuario.identificador, livro.isbn_normalizado
        ):
            raise RegraReservaError(
                f"Usuário '{usuario.identificador}' já possui empréstimo ativo do "
                f"livro '{livro.titulo}' e não pode reservá-lo."
            )

        if self._buscar_reserva_ativa_na_fila(usuario.identificador, fila) is not None:
            raise RegraReservaError(
                f"Usuário '{usuario.identificador}' já possui reserva ativa para o "
                f"livro '{livro.titulo}'."
            )

        exemplares_livres = self._calcular_exemplares_livres(livro, fila)
        if exemplares_livres > 0:
            raise RegraReservaError(
                f"Há {exemplares_livres} exemplar(es) livre(s) do livro '{livro.titulo}' "
                "para empréstimo imediato; reserva não permitida."
            )

        self._seq_reserva += 1
        reserva_id = f"RES-{self._seq_reserva:06d}"
        reserva = Reserva(
            reserva_id=reserva_id,
            usuario_id=usuario.identificador,
            isbn=livro.isbn,
            data_reserva=data_efetiva,
            ordem_chegada=self._seq_reserva,
        )
        fila.append(reserva)
        self._reservas[reserva.id] = reserva
        return reserva

    def cancelar_reserva(
        self,
        usuario_id: str,
        isbn: str,
        data_cancelamento: Optional[Union[date, datetime]] = None,
    ) -> Reserva:
        usuario = self.obter_usuario(usuario_id)
        livro = self._obter_livro_obrigatorio(isbn)
        fila = self._filas_reservas[livro.isbn_normalizado]
        reserva = self._buscar_reserva_ativa_na_fila(usuario.identificador, fila)
        if reserva is None:
            raise RegistroNaoEncontradoError(
                f"Nenhuma reserva ativa encontrada para o usuário '{usuario.identificador}' "
                f"no livro '{livro.isbn}'."
            )
        fila.remove(reserva)
        reserva.cancelar(data_cancelamento)
        return reserva

    def cancelar_reserva_por_id(
        self,
        reserva_id: str,
        data_cancelamento: Optional[Union[date, datetime]] = None,
    ) -> Reserva:
        rid = _validar_texto_obrigatorio(reserva_id, "reserva_id")
        reserva = self._reservas.get(rid)
        if reserva is None:
            raise RegistroNaoEncontradoError(f"Reserva '{rid}' não encontrada.")
        if not reserva.ativa:
            raise RegraReservaError(f"A reserva '{rid}' já foi encerrada.")
        chave_isbn = _normalizar_isbn(reserva.isbn)
        self._filas_reservas[chave_isbn].remove(reserva)
        reserva.cancelar(data_cancelamento)
        return reserva

    def consultar_fila_reservas(self, isbn: str) -> list[Reserva]:
        livro = self._obter_livro_obrigatorio(isbn)
        return list(self._filas_reservas[livro.isbn_normalizado])

    def consultar_reservas_usuario(
        self, usuario_id: str, *, apenas_ativas: bool = True
    ) -> list[Reserva]:
        uid = self.obter_usuario(usuario_id).identificador
        return [
            reserva
            for reserva in self._reservas.values()
            if reserva.usuario_id == uid and (not apenas_ativas or reserva.ativa)
        ]

    # --- Consulta e Quitação de Multas ---

    def consultar_multas(self, usuario_id: str) -> Decimal:
        return self.obter_usuario(usuario_id).multas_pendentes

    def simular_multa(self, dias_atraso: int) -> Decimal:
        return self._calculadora_multa.calcular(dias_atraso)

    def quitar_multas(
        self,
        usuario_id: str,
        valor: Optional[Union[Decimal, int, float, str]] = None,
        data_pagamento: Optional[Union[date, datetime]] = None,
    ) -> RegistroPagamentoMulta:
        usuario = self.obter_usuario(usuario_id)
        return usuario.quitar_multa(valor=valor, data_pagamento=data_pagamento)

    # --- Helpers Internos ---

    def _obter_livro_obrigatorio(self, isbn: str) -> Livro:
        chave = _normalizar_isbn(isbn)
        livro = self._livros.get(chave)
        if livro is None:
            raise RegistroNaoEncontradoError(
                f"Livro com ISBN '{isbn}' não encontrado no acervo."
            )
        return livro

    def _usuario_possui_emprestimo_ativo(
        self, usuario_id: str, isbn_normalizado: str
    ) -> bool:
        return any(
            emp.ativo
            and emp.usuario_id == usuario_id
            and _normalizar_isbn(emp.isbn) == isbn_normalizado
            for emp in self._emprestimos.values()
        )

    @staticmethod
    def _buscar_reserva_ativa_na_fila(
        usuario_id: str, fila: deque[Reserva]
    ) -> Optional[Reserva]:
        for reserva in fila:
            if reserva.ativa and reserva.usuario_id == usuario_id:
                return reserva
        return None

    @staticmethod
    def _calcular_exemplares_livres(livro: Livro, fila: deque[Reserva]) -> int:
        reservados_em_espera = min(livro.exemplares_disponiveis, len(fila))
        return max(0, livro.exemplares_disponiveis - reservados_em_espera)


def _executar_verificacao() -> None:
    """Executa cenários completos de validação de todos os requisitos funcionais."""
    biblioteca = Biblioteca()

    # 1. Cadastro e consulta de livros
    livro1 = biblioteca.cadastrar_livro(
        isbn="978-85-7522-563-9",
        titulo="Entendendo Algoritmos",
        autor="Aditya Y. Bhargava",
        ano_publicacao=2017,
        quantidade_exemplares=1,
    )
    livro2 = biblioteca.cadastrar_livro(
        isbn="978-85-359-0277-8",
        titulo="A Hora da Estrela",
        autor="Clarice Lispector",
        ano_publicacao=1977,
        quantidade_exemplares=2,
    )
    livro3 = biblioteca.cadastrar_livro(
        isbn="978-0-13-468599-1",
        titulo="Programação Orientada a Objetos em Python",
        autor="José da Silva",
        ano_publicacao=2022,
        quantidade_exemplares=2,
    )

    # Bloqueio de ISBN duplicado (com e sem hífens)
    try:
        biblioteca.cadastrar_livro(
            isbn="9788575225639",
            titulo="Duplicado",
            autor="Outro",
            ano_publicacao=2020,
            quantidade_exemplares=1,
        )
        raise AssertionError("Deveria impedir cadastro de ISBN duplicado.")
    except RegistroDuplicadoError:
        pass

    assert biblioteca.consultar_livro_por_isbn("9788575225639") is livro1
    assert biblioteca.consultar_livros_por_titulo("algoritmos") == [livro1]
    assert biblioteca.consultar_livros_por_autor("jose") == [livro3]
    assert biblioteca.consultar_livros_por_autor("clarice") == [livro2]

    # Cadastro de usuários com perfis distintos
    u_est = biblioteca.cadastrar_usuario("U01", "Ana Paula", PerfilUsuario.ESTUDANTE)
    u_prof = biblioteca.cadastrar_usuario("U02", "Carlos Mendes", "professor")
    u_com = biblioteca.cadastrar_usuario("U03", "Beatriz Lima", "comunidade")
    u_com2 = biblioteca.cadastrar_usuario("U04", "Daniel Souza", PerfilUsuario.COMUNIDADE)

    assert (u_est.limite_emprestimos, u_est.prazo_emprestimo_dias) == (3, 14)
    assert (u_prof.limite_emprestimos, u_prof.prazo_emprestimo_dias) == (5, 30)
    assert (u_com.limite_emprestimos, u_com.prazo_emprestimo_dias) == (2, 7)

    # 2. Controle de empréstimo, limite por perfil e devolução
    data_base = date(2026, 3, 1)
    emp1 = biblioteca.registrar_emprestimo("U03", livro1.isbn, data_base)
    emp2 = biblioteca.registrar_emprestimo("U03", livro2.isbn, data_base)
    assert emp1.data_prevista_devolucao == date(2026, 3, 8)
    assert livro1.exemplares_disponiveis == 0
    assert livro2.exemplares_disponiveis == 1

    # Usuário comunidade com limite 2 não pode fazer 3º empréstimo simultâneo
    try:
        biblioteca.registrar_emprestimo("U03", livro3.isbn, data_base)
        raise AssertionError("Deveria bloquear empréstimo acima do limite do perfil.")
    except LimiteEmprestimosError:
        pass

    # 3. Fila de reserva FIFO, proibições e prioridade na devolução
    res_est = biblioteca.reservar_livro("U01", livro1.isbn, date(2026, 3, 2))
    res_prof = biblioteca.reservar_livro("U02", livro1.isbn, date(2026, 3, 3))
    assert [r.usuario_id for r in biblioteca.consultar_fila_reservas(livro1.isbn)] == [
        "U01",
        "U02",
    ]

    # Impede reserva duplicada pelo mesmo usuário
    try:
        biblioteca.reservar_livro("U01", livro1.isbn, date(2026, 3, 3))
        raise AssertionError("Deveria impedir reserva duplicada pelo mesmo usuário.")
    except RegraReservaError:
        pass

    # Impede reservar livro que já está emprestado ao próprio usuário
    try:
        biblioteca.reservar_livro("U03", livro1.isbn, date(2026, 3, 3))
        raise AssertionError("Deveria impedir reserva de livro já emprestado ao usuário.")
    except RegraReservaError:
        pass

    # Impede reserva quando há exemplares livres disponíveis
    try:
        biblioteca.reservar_livro("U04", livro2.isbn, date(2026, 3, 3))
        raise AssertionError("Deveria impedir reserva quando há exemplar livre.")
    except RegraReservaError:
        pass

    # Devolução no prazo do livro1 (ainda com fila [U01, U02])
    biblioteca.registrar_devolucao(emp1.id, date(2026, 3, 8))
    assert livro1.exemplares_disponiveis == 1
    assert not emp1.ativo
    assert emp1.dias_atraso == 0
    assert emp1.multa_aplicada == Decimal("0.00")

    # Segundo da fila (U02) ou usuário fora da fila (U04) não pode tomar a frente de U01
    for usuario_sem_prioridade in ("U02", "U04"):
        try:
            biblioteca.registrar_emprestimo(
                usuario_sem_prioridade, livro1.isbn, date(2026, 3, 9)
            )
            raise AssertionError("Deveria garantir prioridade exclusiva ao 1º da fila.")
        except ReservaPrioridadeError:
            pass

    # Primeiro da fila (U01) efetua o empréstimo normalmente
    emp_u01 = biblioteca.registrar_emprestimo("U01", livro1.isbn, date(2026, 3, 9))
    assert res_est.status == StatusReserva.ATENDIDA
    assert [r.usuario_id for r in biblioteca.consultar_fila_reservas(livro1.isbn)] == [
        "U02"
    ]

    # Cancelamento de reserva de U02 e reserva por U04
    biblioteca.cancelar_reserva_por_id(res_prof.id, date(2026, 3, 10))
    assert res_prof.status == StatusReserva.CANCELADA
    assert biblioteca.consultar_fila_reservas(livro1.isbn) == []

    biblioteca.reservar_livro("U04", livro1.isbn, date(2026, 3, 10))
    biblioteca.cancelar_reserva("U04", livro1.isbn, date(2026, 3, 11))
    assert biblioteca.consultar_fila_reservas(livro1.isbn) == []

    # 4. Cálculo progressivo de multa, bloqueio, consulta e quitação
    assert biblioteca.simular_multa(0) == Decimal("0.00")
    assert biblioteca.simular_multa(3) == Decimal("4.50")    # 3 * 1.50
    assert biblioteca.simular_multa(8) == Decimal("16.50")   # 5*1.50 + 3*3.00
    assert biblioteca.simular_multa(20) == Decimal("62.50")  # 5*1.50 + 10*3.00 + 5*5.00
    assert biblioteca.simular_multa(60) == Decimal("150.00") # Teto máximo

    # U03 devolve emp2 (previsto 2026-03-08) em 2026-03-28 => 20 dias de atraso (R$ 62,50)
    biblioteca.registrar_devolucao(emp2.id, date(2026, 3, 28))
    assert emp2.dias_atraso == 20
    assert emp2.multa_aplicada == Decimal("62.50")
    assert biblioteca.consultar_multas("U03") == Decimal("62.50")

    # Multa pendente bloqueia novos empréstimos
    try:
        biblioteca.registrar_emprestimo("U03", livro3.isbn, date(2026, 3, 29))
        raise AssertionError("Deveria bloquear empréstimo com multa pendente.")
    except MultaPendenteError:
        pass

    # Quitação parcial mantém bloqueio; quitação total libera novos empréstimos
    comp_parcial = biblioteca.quitar_multas("U03", "22.50", date(2026, 3, 29))
    assert comp_parcial.saldo_restante == Decimal("40.00")
    assert biblioteca.consultar_multas("U03") == Decimal("40.00")

    try:
        biblioteca.registrar_emprestimo("U03", livro3.isbn, date(2026, 3, 29))
        raise AssertionError("Deveria continuar bloqueando com saldo devedor restante.")
    except MultaPendenteError:
        pass

    comp_final = biblioteca.quitar_multas("U03", data_pagamento=date(2026, 3, 30))
    assert comp_final.valor_pago == Decimal("40.00")
    assert comp_final.saldo_restante == Decimal("0.00")
    assert biblioteca.consultar_multas("U03") == Decimal("0.00")

    emp_liberado = biblioteca.registrar_emprestimo("U03", livro3.isbn, date(2026, 3, 30))
    assert emp_liberado.ativo
    assert emp_u01.ativo

    print("Todos os cenários do sistema de Gestão de Biblioteca foram validados com sucesso!")


if __name__ == "__main__":
    _executar_verificacao()
