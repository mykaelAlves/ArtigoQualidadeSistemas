from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from enum import Enum
from typing import Deque, Dict, List, Optional, Sequence, Tuple, Union
import unicodedata

_DUAS_CASAS = Decimal("0.01")
_ZERO = Decimal("0.00")


class BibliotecaError(Exception):
    """Exceção base para erros de domínio do sistema de gestão de biblioteca."""


class ValidationError(BibliotecaError):
    """Lançada quando os dados informados violam regras de validação."""


class RegistroDuplicadoError(BibliotecaError):
    """Lançada ao tentar cadastrar um livro ou usuário já existente."""


class RegistroNaoEncontradoError(BibliotecaError):
    """Lançada quando um livro, usuário, empréstimo ou reserva não é encontrado."""


class EmprestimoNaoPermitidoError(BibliotecaError):
    """Lançada quando uma tentativa de empréstimo viola as regras da biblioteca."""


class ReservaNaoPermitidaError(BibliotecaError):
    """Lançada quando uma operação de reserva não é permitida."""


class DevolucaoError(BibliotecaError):
    """Lançada quando uma devolução não pode ser processada."""


class MultaError(BibliotecaError):
    """Lançada quando uma operação relacionada a multas é inválida."""


def _validar_texto_nao_vazio(valor: str, nome_campo: str) -> str:
    if not isinstance(valor, str):
        raise ValidationError(f"{nome_campo} deve ser uma string.")
    texto = valor.strip()
    if not texto:
        raise ValidationError(f"{nome_campo} não pode ser vazio.")
    return texto


def _normalizar_isbn(isbn: str) -> str:
    texto = _validar_texto_nao_vazio(isbn, "ISBN")
    normalizado = texto.replace("-", "").replace(" ", "").upper()
    if not normalizado:
        raise ValidationError("ISBN inválido.")
    return normalizado


def _normalizar_busca(texto: str) -> str:
    texto_limpo = _validar_texto_nao_vazio(texto, "Termo de busca")
    decomposto = unicodedata.normalize("NFKD", texto_limpo)
    sem_acentos = "".join(ch for ch in decomposto if not unicodedata.combining(ch))
    return sem_acentos.casefold()


def _validar_inteiro(
    valor: int,
    nome_campo: str,
    minimo: Optional[int] = None,
    maximo: Optional[int] = None,
) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ValidationError(f"{nome_campo} deve ser um número inteiro.")
    if minimo is not None and valor < minimo:
        raise ValidationError(f"{nome_campo} deve ser maior ou igual a {minimo}.")
    if maximo is not None and valor > maximo:
        raise ValidationError(f"{nome_campo} deve ser menor ou igual a {maximo}.")
    return valor


def _validar_data(valor: Optional[date], nome_campo: str = "Data") -> date:
    if valor is None:
        return date.today()
    if isinstance(valor, datetime):
        return valor.date()
    if not isinstance(valor, date):
        raise ValidationError(f"{nome_campo} deve ser uma instância de datetime.date.")
    return valor


def _converter_decimal(
    valor: Union[Decimal, int, float, str],
    nome_campo: str = "Valor",
    quantizar: bool = True,
) -> Decimal:
    if isinstance(valor, bool) or not isinstance(valor, (Decimal, int, float, str)):
        raise ValidationError(f"{nome_campo} deve ser um valor numérico válido.")
    try:
        dec = valor if isinstance(valor, Decimal) else Decimal(str(valor))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"{nome_campo} possui formato numérico inválido.") from exc
    if not dec.is_finite():
        raise ValidationError(f"{nome_campo} deve ser um número finito.")
    if quantizar:
        return dec.quantize(_DUAS_CASAS, rounding=ROUND_HALF_UP)
    return dec


class PerfilUsuario(str, Enum):
    """Perfis padrão de usuário suportados pela biblioteca."""

    ESTUDANTE = "estudante"
    PROFESSOR = "professor"
    COMUNIDADE = "comunidade"


class StatusEmprestimo(str, Enum):
    """Estados possíveis de um empréstimo."""

    ATIVO = "ativo"
    DEVOLVIDO = "devolvido"


class StatusReserva(str, Enum):
    """Estados possíveis de uma reserva na fila."""

    ATIVA = "ativa"
    CONCLUIDA = "concluida"
    CANCELADA = "cancelada"


@dataclass(frozen=True)
class PoliticaPerfil:
    """Regras de empréstimo associadas a um perfil de usuário."""

    perfil: Union[PerfilUsuario, str]
    limite_emprestimos: int
    prazo_dias: int

    def __post_init__(self) -> None:
        if isinstance(self.perfil, PerfilUsuario):
            perfil_norm: Union[PerfilUsuario, str] = self.perfil
        else:
            texto = _validar_texto_nao_vazio(self.perfil, "Perfil").casefold()
            try:
                perfil_norm = PerfilUsuario(texto)
            except ValueError:
                perfil_norm = texto
        object.__setattr__(self, "perfil", perfil_norm)
        _validar_inteiro(self.limite_emprestimos, "Limite de empréstimos", minimo=1)
        _validar_inteiro(self.prazo_dias, "Prazo padrão em dias", minimo=1)

    @property
    def nome_perfil(self) -> str:
        return self.perfil.value if isinstance(self.perfil, PerfilUsuario) else self.perfil


@dataclass(frozen=True)
class FaixaMulta:
    """Define uma faixa progressiva de valor diário de multa por atraso."""

    ate_dia: Optional[int]
    valor_diario: Decimal

    def __post_init__(self) -> None:
        if self.ate_dia is not None:
            _validar_inteiro(self.ate_dia, "Dia limite da faixa", minimo=1)
        valor = _converter_decimal(self.valor_diario, "Valor diário da faixa", quantizar=False)
        if valor < _ZERO:
            raise ValidationError("Valor diário da faixa não pode ser negativo.")
        object.__setattr__(self, "valor_diario", valor)


class CalculadoraMulta(ABC):
    """Interface abstrata para cálculo de multa por atraso na devolução."""

    @abstractmethod
    def calcular(self, dias_atraso: int) -> Decimal:
        """Retorna o valor da multa para a quantidade informada de dias de atraso."""


class CalculadoraMultaProgressiva(CalculadoraMulta):
    """Calcula multas progressivamente por faixas crescentes e teto opcional."""

    def __init__(
        self,
        faixas: Optional[Sequence[FaixaMulta]] = None,
        teto_maximo: Optional[Union[Decimal, int, float, str]] = Decimal("150.00"),
    ) -> None:
        if faixas is None:
            faixas_validadas: Tuple[FaixaMulta, ...] = (
                FaixaMulta(ate_dia=5, valor_diario=Decimal("1.50")),
                FaixaMulta(ate_dia=15, valor_diario=Decimal("3.00")),
                FaixaMulta(ate_dia=None, valor_diario=Decimal("5.00")),
            )
        else:
            lista = list(faixas)
            if not lista:
                raise ValidationError("É necessário informar ao menos uma faixa de multa.")
            ultimo_limite = 0
            for idx, faixa in enumerate(lista):
                if not isinstance(faixa, FaixaMulta):
                    raise ValidationError("Todas as faixas devem ser instâncias de FaixaMulta.")
                if faixa.ate_dia is None:
                    if idx != len(lista) - 1:
                        raise ValidationError("Apenas a última faixa pode possuir ate_dia=None.")
                else:
                    if faixa.ate_dia <= ultimo_limite:
                        raise ValidationError(
                            "Os limites de dias das faixas devem ser estritamente crescentes."
                        )
                    ultimo_limite = faixa.ate_dia
            faixas_validadas = tuple(lista)

        self._faixas = faixas_validadas
        if teto_maximo is None:
            self._teto_maximo: Optional[Decimal] = None
        else:
            teto = _converter_decimal(teto_maximo, "Teto máximo da multa")
            if teto < _ZERO:
                raise ValidationError("Teto máximo da multa não pode ser negativo.")
            self._teto_maximo = teto

    @property
    def faixas(self) -> Tuple[FaixaMulta, ...]:
        return self._faixas

    @property
    def teto_maximo(self) -> Optional[Decimal]:
        return self._teto_maximo

    def calcular(self, dias_atraso: int) -> Decimal:
        _validar_inteiro(dias_atraso, "Dias de atraso", minimo=0)
        if dias_atraso == 0:
            return _ZERO

        total = Decimal("0")
        restantes = dias_atraso
        dia_anterior = 0

        for faixa in self._faixas:
            if restantes <= 0:
                break
            if faixa.ate_dia is None:
                dias_na_faixa = restantes
            else:
                capacidade = faixa.ate_dia - dia_anterior
                dias_na_faixa = min(restantes, capacidade)
                dia_anterior = faixa.ate_dia
            total += faixa.valor_diario * dias_na_faixa
            restantes -= dias_na_faixa

        if restantes > 0:
            total += self._faixas[-1].valor_diario * restantes

        resultado = total.quantize(_DUAS_CASAS, rounding=ROUND_HALF_UP)
        if self._teto_maximo is not None:
            resultado = min(resultado, self._teto_maximo)
        return resultado


@dataclass(frozen=True)
class PagamentoMulta:
    """Registro imutável de quitação (total ou parcial) de multa."""

    id: str
    usuario_id: str
    valor_pago: Decimal
    data_pagamento: date
    saldo_restante: Decimal


@dataclass(frozen=True)
class SituacaoMultas:
    """Resumo financeiro das multas de um usuário."""

    usuario_id: str
    multas_pendentes: Decimal
    total_multas_pagas: Decimal
    bloqueado_para_emprestimos: bool
    historico_pagamentos: Tuple[PagamentoMulta, ...]


class Livro:
    """Representa um livro cadastrado no acervo e controla seus exemplares."""

    def __init__(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_total: int,
    ) -> None:
        self._isbn_chave = _normalizar_isbn(isbn)
        self._isbn = _validar_texto_nao_vazio(isbn, "ISBN")
        self._titulo = _validar_texto_nao_vazio(titulo, "Título")
        self._autor = _validar_texto_nao_vazio(autor, "Autor")
        self._ano_publicacao = _validar_inteiro(
            ano_publicacao, "Ano de publicação", minimo=1, maximo=9999
        )
        self._quantidade_total = _validar_inteiro(
            quantidade_total, "Quantidade de exemplares", minimo=1
        )
        self._exemplares_emprestados = 0

    @property
    def isbn(self) -> str:
        return self._isbn

    @property
    def isbn_normalizado(self) -> str:
        return self._isbn_chave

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
    def exemplares_emprestados(self) -> int:
        return self._exemplares_emprestados

    @property
    def exemplares_disponiveis(self) -> int:
        return self._quantidade_total - self._exemplares_emprestados

    def _adicionar_exemplares(self, quantidade: int) -> None:
        qtd = _validar_inteiro(quantidade, "Quantidade adicional", minimo=1)
        self._quantidade_total += qtd

    def _registrar_saida(self) -> None:
        if self.exemplares_disponiveis <= 0:
            raise EmprestimoNaoPermitidoError(
                f"Não há exemplares disponíveis para o livro '{self._titulo}' (ISBN {self._isbn})."
            )
        self._exemplares_emprestados += 1

    def _registrar_retorno(self) -> None:
        if self._exemplares_emprestados <= 0:
            raise DevolucaoError(
                f"Não há exemplares emprestados para o livro '{self._titulo}' (ISBN {self._isbn})."
            )
        self._exemplares_emprestados -= 1

    def __repr__(self) -> str:
        return (
            f"Livro(isbn={self._isbn!r}, titulo={self._titulo!r}, autor={self._autor!r}, "
            f"ano_publicacao={self._ano_publicacao}, "
            f"disponiveis={self.exemplares_disponiveis}/{self._quantidade_total})"
        )


class Usuario:
    """Representa um usuário da biblioteca com seu perfil e saldo de multas."""

    def __init__(
        self,
        usuario_id: str,
        nome: str,
        politica: PoliticaPerfil,
    ) -> None:
        if not isinstance(politica, PoliticaPerfil):
            raise ValidationError("Política de perfil inválida.")
        self._id = _validar_texto_nao_vazio(usuario_id, "Identificador do usuário")
        self._nome = _validar_texto_nao_vazio(nome, "Nome do usuário")
        self._politica = politica
        self._multas_pendentes = _ZERO
        self._total_multas_pagas = _ZERO
        self._historico_pagamentos: List[PagamentoMulta] = []

    @property
    def id(self) -> str:
        return self._id

    @property
    def nome(self) -> str:
        return self._nome

    @property
    def perfil(self) -> Union[PerfilUsuario, str]:
        return self._politica.perfil

    @property
    def nome_perfil(self) -> str:
        return self._politica.nome_perfil

    @property
    def politica(self) -> PoliticaPerfil:
        return self._politica

    @property
    def limite_emprestimos(self) -> int:
        return self._politica.limite_emprestimos

    @property
    def prazo_emprestimo_dias(self) -> int:
        return self._politica.prazo_dias

    @property
    def multas_pendentes(self) -> Decimal:
        return self._multas_pendentes

    @property
    def total_multas_pagas(self) -> Decimal:
        return self._total_multas_pagas

    @property
    def historico_pagamentos(self) -> Tuple[PagamentoMulta, ...]:
        return tuple(self._historico_pagamentos)

    def _adicionar_multa(self, valor: Decimal) -> None:
        valor_dec = _converter_decimal(valor, "Valor da multa")
        if valor_dec < _ZERO:
            raise MultaError("Valor da multa não pode ser negativo.")
        if valor_dec > _ZERO:
            self._multas_pendentes = (self._multas_pendentes + valor_dec).quantize(
                _DUAS_CASAS, rounding=ROUND_HALF_UP
            )

    def _quitar_multa(
        self,
        pagamento_id: str,
        valor: Optional[Union[Decimal, int, float, str]],
        data_pagamento: date,
    ) -> PagamentoMulta:
        if self._multas_pendentes <= _ZERO:
            raise MultaError(f"Usuário '{self._id}' não possui multas pendentes para quitação.")

        if valor is None:
            valor_pagamento = self._multas_pendentes
        else:
            valor_bruto = _converter_decimal(valor, "Valor do pagamento", quantizar=False)
            valor_pagamento = valor_bruto.quantize(_DUAS_CASAS, rounding=ROUND_HALF_UP)
            if valor_pagamento != valor_bruto:
                raise ValidationError("Valor do pagamento deve ter no máximo duas casas decimais.")
            if valor_pagamento <= _ZERO:
                raise MultaError("Valor do pagamento deve ser maior que zero.")
            if valor_pagamento > self._multas_pendentes:
                raise MultaError(
                    f"Valor do pagamento (R$ {valor_pagamento:.2f}) excede a multa pendente "
                    f"(R$ {self._multas_pendentes:.2f})."
                )

        self._multas_pendentes = (self._multas_pendentes - valor_pagamento).quantize(
            _DUAS_CASAS, rounding=ROUND_HALF_UP
        )
        self._total_multas_pagas = (self._total_multas_pagas + valor_pagamento).quantize(
            _DUAS_CASAS, rounding=ROUND_HALF_UP
        )
        registro = PagamentoMulta(
            id=pagamento_id,
            usuario_id=self._id,
            valor_pago=valor_pagamento,
            data_pagamento=data_pagamento,
            saldo_restante=self._multas_pendentes,
        )
        self._historico_pagamentos.append(registro)
        return registro

    def __repr__(self) -> str:
        return (
            f"Usuario(id={self._id!r}, nome={self._nome!r}, perfil={self.nome_perfil!r}, "
            f"multas_pendentes=Decimal({str(self._multas_pendentes)!r}))"
        )


class Emprestimo:
    """Representa um registro de empréstimo de um exemplar."""

    def __init__(
        self,
        emprestimo_id: str,
        usuario_id: str,
        isbn: str,
        data_emprestimo: date,
        data_prevista_devolucao: date,
    ) -> None:
        self._id = _validar_texto_nao_vazio(emprestimo_id, "ID do empréstimo")
        self._usuario_id = _validar_texto_nao_vazio(usuario_id, "ID do usuário")
        self._isbn = _validar_texto_nao_vazio(isbn, "ISBN")
        self._data_emprestimo = _validar_data(data_emprestimo, "Data de empréstimo")
        self._data_prevista_devolucao = _validar_data(
            data_prevista_devolucao, "Data prevista de devolução"
        )
        if self._data_prevista_devolucao < self._data_emprestimo:
            raise ValidationError(
                "Data prevista de devolução não pode ser anterior à data do empréstimo."
            )
        self._data_devolucao_efetiva: Optional[date] = None
        self._status = StatusEmprestimo.ATIVO
        self._dias_atraso = 0
        self._multa_gerada = _ZERO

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
    def status(self) -> StatusEmprestimo:
        return self._status

    @property
    def esta_ativo(self) -> bool:
        return self._status == StatusEmprestimo.ATIVO

    @property
    def dias_atraso(self) -> int:
        return self._dias_atraso

    @property
    def multa_gerada(self) -> Decimal:
        return self._multa_gerada

    def calcular_dias_atraso(self, data_referencia: Optional[date] = None) -> int:
        ref = _validar_data(data_referencia, "Data de referência")
        if self._status == StatusEmprestimo.DEVOLVIDO:
            return self._dias_atraso
        return max(0, (ref - self._data_prevista_devolucao).days)

    def esta_em_atraso(self, data_referencia: Optional[date] = None) -> bool:
        return self.calcular_dias_atraso(data_referencia) > 0

    def _encerrar(self, data_devolucao: date, dias_atraso: int, multa_gerada: Decimal) -> None:
        if self._status != StatusEmprestimo.ATIVO:
            raise DevolucaoError(
                f"Empréstimo '{self._id}' já foi encerrado em {self._data_devolucao_efetiva}."
            )
        if data_devolucao < self._data_emprestimo:
            raise DevolucaoError(
                f"Data de devolução ({data_devolucao}) não pode ser anterior à data "
                f"do empréstimo ({self._data_emprestimo})."
            )
        self._data_devolucao_efetiva = data_devolucao
        self._dias_atraso = dias_atraso
        self._multa_gerada = multa_gerada
        self._status = StatusEmprestimo.DEVOLVIDO

    def __repr__(self) -> str:
        return (
            f"Emprestimo(id={self._id!r}, usuario_id={self._usuario_id!r}, isbn={self._isbn!r}, "
            f"status={self._status.value!r}, previsto={self._data_prevista_devolucao.isoformat()!r})"
        )


class Reserva:
    """Representa uma solicitação de reserva na fila FIFO de um livro."""

    def __init__(
        self,
        reserva_id: str,
        usuario_id: str,
        isbn: str,
        data_reserva: date,
    ) -> None:
        self._id = _validar_texto_nao_vazio(reserva_id, "ID da reserva")
        self._usuario_id = _validar_texto_nao_vazio(usuario_id, "ID do usuário")
        self._isbn = _validar_texto_nao_vazio(isbn, "ISBN")
        self._data_reserva = _validar_data(data_reserva, "Data da reserva")
        self._status = StatusReserva.ATIVA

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
    def status(self) -> StatusReserva:
        return self._status

    @property
    def esta_ativa(self) -> bool:
        return self._status == StatusReserva.ATIVA

    def _concluir(self) -> None:
        if self._status != StatusReserva.ATIVA:
            raise ReservaNaoPermitidaError(f"Reserva '{self._id}' não está ativa.")
        self._status = StatusReserva.CONCLUIDA

    def _cancelar(self) -> None:
        if self._status != StatusReserva.ATIVA:
            raise ReservaNaoPermitidaError(
                f"Reserva '{self._id}' não pode ser cancelada (status: '{self._status.value}')."
            )
        self._status = StatusReserva.CANCELADA

    def __repr__(self) -> str:
        return (
            f"Reserva(id={self._id!r}, usuario_id={self._usuario_id!r}, isbn={self._isbn!r}, "
            f"status={self._status.value!r})"
        )


class Biblioteca:
    """Coordena cadastro, empréstimos, devoluções, reservas e multas da biblioteca."""

    def __init__(
        self,
        calculadora_multa: Optional[CalculadoraMulta] = None,
        politicas_perfil: Optional[Sequence[PoliticaPerfil]] = None,
        limite_bloqueio_multa: Union[Decimal, int, float, str] = _ZERO,
    ) -> None:
        if calculadora_multa is None:
            self._calculadora_multa: CalculadoraMulta = CalculadoraMultaProgressiva()
        elif isinstance(calculadora_multa, CalculadoraMulta):
            self._calculadora_multa = calculadora_multa
        else:
            raise ValidationError("calculadora_multa deve implementar CalculadoraMulta.")

        limite_bloqueio = _converter_decimal(limite_bloqueio_multa, "Limite de bloqueio de multa")
        if limite_bloqueio < _ZERO:
            raise ValidationError("Limite de bloqueio de multa não pode ser negativo.")
        self._limite_bloqueio_multa = limite_bloqueio

        self._politicas_perfil: Dict[str, PoliticaPerfil] = {}
        if politicas_perfil is None:
            padroes = (
                PoliticaPerfil(PerfilUsuario.ESTUDANTE, limite_emprestimos=3, prazo_dias=14),
                PoliticaPerfil(PerfilUsuario.PROFESSOR, limite_emprestimos=5, prazo_dias=30),
                PoliticaPerfil(PerfilUsuario.COMUNIDADE, limite_emprestimos=2, prazo_dias=7),
            )
            for politica in padroes:
                self._politicas_perfil[politica.nome_perfil] = politica
        else:
            lista_politicas = list(politicas_perfil)
            if not lista_politicas:
                raise ValidationError("É necessário configurar ao menos uma política de perfil.")
            for politica in lista_politicas:
                if not isinstance(politica, PoliticaPerfil):
                    raise ValidationError("Todas as políticas devem ser instâncias de PoliticaPerfil.")
                if politica.nome_perfil in self._politicas_perfil:
                    raise RegistroDuplicadoError(
                        f"Política duplicada para o perfil '{politica.nome_perfil}'."
                    )
                self._politicas_perfil[politica.nome_perfil] = politica

        self._livros: Dict[str, Livro] = {}
        self._usuarios: Dict[str, Usuario] = {}
        self._emprestimos: Dict[str, Emprestimo] = {}
        self._reservas: Dict[str, Reserva] = {}
        self._filas_reserva: Dict[str, Deque[Reserva]] = {}

        self._seq_emprestimos = 0
        self._seq_reservas = 0
        self._seq_pagamentos = 0

    @staticmethod
    def _normalizar_chave_perfil(perfil: Union[PerfilUsuario, str]) -> str:
        if isinstance(perfil, PerfilUsuario):
            return perfil.value
        return _validar_texto_nao_vazio(perfil, "Perfil").casefold()

    def definir_politica_perfil(
        self,
        perfil: Union[PerfilUsuario, str],
        limite_emprestimos: int,
        prazo_dias: int,
    ) -> PoliticaPerfil:
        politica = PoliticaPerfil(
            perfil=perfil,
            limite_emprestimos=limite_emprestimos,
            prazo_dias=prazo_dias,
        )
        self._politicas_perfil[politica.nome_perfil] = politica
        for usuario in self._usuarios.values():
            if usuario.nome_perfil == politica.nome_perfil:
                usuario._politica = politica
        return politica

    def obter_politica_perfil(self, perfil: Union[PerfilUsuario, str]) -> PoliticaPerfil:
        chave = self._normalizar_chave_perfil(perfil)
        if chave not in self._politicas_perfil:
            disponiveis = ", ".join(sorted(self._politicas_perfil.keys()))
            raise ValidationError(
                f"Perfil '{chave}' não possui política configurada. Perfis disponíveis: {disponiveis}."
            )
        return self._politicas_perfil[chave]

    # --- Cadastro e consulta de livros ---

    def cadastrar_livro(
        self,
        isbn: str,
        titulo: str,
        autor: str,
        ano_publicacao: int,
        quantidade_exemplares: int,
    ) -> Livro:
        chave_isbn = _normalizar_isbn(isbn)
        if chave_isbn in self._livros:
            raise RegistroDuplicadoError(
                f"Já existe um livro cadastrado com o ISBN '{isbn.strip()}'."
            )
        livro = Livro(
            isbn=isbn,
            titulo=titulo,
            autor=autor,
            ano_publicacao=ano_publicacao,
            quantidade_total=quantidade_exemplares,
        )
        self._livros[chave_isbn] = livro
        self._filas_reserva[chave_isbn] = deque()
        return livro

    def adicionar_exemplares(self, isbn: str, quantidade: int) -> Livro:
        livro = self.obter_livro(isbn)
        livro._adicionar_exemplares(quantidade)
        return livro

    def obter_livro(self, isbn: str) -> Livro:
        chave = _normalizar_isbn(isbn)
        livro = self._livros.get(chave)
        if livro is None:
            raise RegistroNaoEncontradoError(f"Livro com ISBN '{isbn}' não encontrado.")
        return livro

    def buscar_livro_por_isbn(self, isbn: str) -> Optional[Livro]:
        chave = _normalizar_isbn(isbn)
        return self._livros.get(chave)

    def buscar_livros_por_titulo(self, titulo: str) -> List[Livro]:
        if not isinstance(titulo, str):
            raise ValidationError("Título para busca deve ser uma string.")
        if not titulo.strip():
            return []
        termo = _normalizar_busca(titulo)
        return [
            livro
            for livro in self._livros.values()
            if termo in _normalizar_busca(livro.titulo)
        ]

    def buscar_livros_por_autor(self, autor: str) -> List[Livro]:
        if not isinstance(autor, str):
            raise ValidationError("Autor para busca deve ser uma string.")
        if not autor.strip():
            return []
        termo = _normalizar_busca(autor)
        return [
            livro
            for livro in self._livros.values()
            if termo in _normalizar_busca(livro.autor)
        ]

    def listar_livros(self) -> List[Livro]:
        return list(self._livros.values())

    # --- Cadastro e consulta de usuários ---

    def cadastrar_usuario(
        self,
        usuario_id: str,
        nome: str,
        perfil: Union[PerfilUsuario, str],
    ) -> Usuario:
        chave_id = _validar_texto_nao_vazio(usuario_id, "Identificador do usuário")
        if chave_id in self._usuarios:
            raise RegistroDuplicadoError(
                f"Já existe um usuário cadastrado com o identificador '{chave_id}'."
            )
        politica = self.obter_politica_perfil(perfil)
        usuario = Usuario(usuario_id=chave_id, nome=nome, politica=politica)
        self._usuarios[chave_id] = usuario
        return usuario

    def obter_usuario(self, usuario_id: str) -> Usuario:
        chave = _validar_texto_nao_vazio(usuario_id, "Identificador do usuário")
        usuario = self._usuarios.get(chave)
        if usuario is None:
            raise RegistroNaoEncontradoError(f"Usuário '{chave}' não encontrado.")
        return usuario

    def buscar_usuario(self, usuario_id: str) -> Optional[Usuario]:
        chave = _validar_texto_nao_vazio(usuario_id, "Identificador do usuário")
        return self._usuarios.get(chave)

    def listar_usuarios(self) -> List[Usuario]:
        return list(self._usuarios.values())

    # --- Controle de empréstimos e devoluções ---

    def usuario_bloqueado_por_multa(self, usuario_id: str) -> bool:
        usuario = self.obter_usuario(usuario_id)
        return usuario.multas_pendentes > self._limite_bloqueio_multa

    def _contar_emprestimos_ativos_usuario(self, usuario_id: str) -> int:
        return sum(
            1
            for emp in self._emprestimos.values()
            if emp.esta_ativo and emp.usuario_id == usuario_id
        )

    def _usuario_possui_livro_emprestado(self, usuario_id: str, chave_isbn: str) -> bool:
        return any(
            emp.esta_ativo
            and emp.usuario_id == usuario_id
            and _normalizar_isbn(emp.isbn) == chave_isbn
            for emp in self._emprestimos.values()
        )

    def emprestar_livro(
        self,
        usuario_id: str,
        isbn: str,
        data_emprestimo: Optional[date] = None,
    ) -> Emprestimo:
        usuario = self.obter_usuario(usuario_id)
        livro = self.obter_livro(isbn)
        data_emp = _validar_data(data_emprestimo, "Data de empréstimo")

        if usuario.multas_pendentes > self._limite_bloqueio_multa:
            raise EmprestimoNaoPermitidoError(
                f"Usuário '{usuario.id}' possui multa pendente de R$ {usuario.multas_pendentes:.2f} "
                "que bloqueia novos empréstimos."
            )

        ativos_usuario = self._contar_emprestimos_ativos_usuario(usuario.id)
        if ativos_usuario >= usuario.limite_emprestimos:
            raise EmprestimoNaoPermitidoError(
                f"Usuário '{usuario.id}' ({usuario.nome_perfil}) atingiu o limite de "
                f"{usuario.limite_emprestimos} empréstimos simultâneos."
            )

        if livro.exemplares_disponiveis <= 0:
            raise EmprestimoNaoPermitidoError(
                f"Não há exemplares disponíveis para o livro '{livro.titulo}' (ISBN {livro.isbn})."
            )

        fila = self._filas_reserva[livro.isbn_normalizado]
        reserva_atendida: Optional[Reserva] = None
        if fila:
            primeiro = fila[0]
            if primeiro.usuario_id == usuario.id:
                reserva_atendida = primeiro
            elif any(res.usuario_id == usuario.id for res in fila):
                raise EmprestimoNaoPermitidoError(
                    f"Usuário '{usuario.id}' está na fila de reserva de '{livro.titulo}', "
                    f"mas a prioridade atual pertence a '{primeiro.usuario_id}'."
                )
            elif livro.exemplares_disponiveis <= len(fila):
                raise EmprestimoNaoPermitidoError(
                    f"Exemplar disponível de '{livro.titulo}' está reservado prioritariamente "
                    f"para o primeiro usuário da fila ('{primeiro.usuario_id}')."
                )

        self._seq_emprestimos += 1
        emprestimo_id = f"EMP-{self._seq_emprestimos:04d}"
        data_prevista = data_emp + timedelta(days=usuario.prazo_emprestimo_dias)
        emprestimo = Emprestimo(
            emprestimo_id=emprestimo_id,
            usuario_id=usuario.id,
            isbn=livro.isbn,
            data_emprestimo=data_emp,
            data_prevista_devolucao=data_prevista,
        )

        livro._registrar_saida()
        if reserva_atendida is not None:
            reserva_atendida._concluir()
            fila.popleft()

        self._emprestimos[emprestimo.id] = emprestimo
        return emprestimo

    def devolver_livro(
        self,
        emprestimo_id: str,
        data_devolucao: Optional[date] = None,
    ) -> Emprestimo:
        emprestimo = self.obter_emprestimo(emprestimo_id)
        if not emprestimo.esta_ativo:
            raise DevolucaoError(f"Empréstimo '{emprestimo.id}' já foi encerrado.")

        data_dev = _validar_data(data_devolucao, "Data de devolução")
        if data_dev < emprestimo.data_emprestimo:
            raise DevolucaoError(
                f"Data de devolução ({data_dev}) não pode ser anterior à data do empréstimo "
                f"({emprestimo.data_emprestimo})."
            )

        livro = self.obter_livro(emprestimo.isbn)
        usuario = self.obter_usuario(emprestimo.usuario_id)

        dias_atraso = max(0, (data_dev - emprestimo.data_prevista_devolucao).days)
        multa = self._calculadora_multa.calcular(dias_atraso) if dias_atraso > 0 else _ZERO

        emprestimo._encerrar(
            data_devolucao=data_dev,
            dias_atraso=dias_atraso,
            multa_gerada=multa,
        )
        livro._registrar_retorno()
        if multa > _ZERO:
            usuario._adicionar_multa(multa)

        return emprestimo

    def devolver_livro_por_usuario(
        self,
        usuario_id: str,
        isbn: str,
        data_devolucao: Optional[date] = None,
    ) -> Emprestimo:
        usuario = self.obter_usuario(usuario_id)
        livro = self.obter_livro(isbn)
        chave_isbn = livro.isbn_normalizado
        for emp in self._emprestimos.values():
            if (
                emp.esta_ativo
                and emp.usuario_id == usuario.id
                and _normalizar_isbn(emp.isbn) == chave_isbn
            ):
                return self.devolver_livro(emp.id, data_devolucao=data_devolucao)
        raise RegistroNaoEncontradoError(
            f"Nenhum empréstimo ativo encontrado para o usuário '{usuario.id}' "
            f"e livro ISBN '{livro.isbn}'."
        )

    def obter_emprestimo(self, emprestimo_id: str) -> Emprestimo:
        chave = _validar_texto_nao_vazio(emprestimo_id, "ID do empréstimo")
        emprestimo = self._emprestimos.get(chave)
        if emprestimo is None:
            raise RegistroNaoEncontradoError(f"Empréstimo '{chave}' não encontrado.")
        return emprestimo

    def listar_emprestimos(
        self,
        usuario_id: Optional[str] = None,
        isbn: Optional[str] = None,
        apenas_ativos: bool = False,
    ) -> List[Emprestimo]:
        user_filter = (
            _validar_texto_nao_vazio(usuario_id, "Identificador do usuário")
            if usuario_id is not None
            else None
        )
        isbn_filter = _normalizar_isbn(isbn) if isbn is not None else None
        resultado: List[Emprestimo] = []
        for emp in self._emprestimos.values():
            if apenas_ativos and not emp.esta_ativo:
                continue
            if user_filter is not None and emp.usuario_id != user_filter:
                continue
            if isbn_filter is not None and _normalizar_isbn(emp.isbn) != isbn_filter:
                continue
            resultado.append(emp)
        return resultado

    def listar_emprestimos_ativos(
        self,
        usuario_id: Optional[str] = None,
        isbn: Optional[str] = None,
    ) -> List[Emprestimo]:
        return self.listar_emprestimos(
            usuario_id=usuario_id,
            isbn=isbn,
            apenas_ativos=True,
        )

    # --- Fila de reserva ---

    def reservar_livro(
        self,
        usuario_id: str,
        isbn: str,
        data_reserva: Optional[date] = None,
    ) -> Reserva:
        usuario = self.obter_usuario(usuario_id)
        livro = self.obter_livro(isbn)
        data_res = _validar_data(data_reserva, "Data da reserva")
        chave_isbn = livro.isbn_normalizado
        fila = self._filas_reserva[chave_isbn]

        if self._usuario_possui_livro_emprestado(usuario.id, chave_isbn):
            raise ReservaNaoPermitidaError(
                f"Usuário '{usuario.id}' já possui empréstimo ativo do livro '{livro.titulo}'."
            )

        if any(res.usuario_id == usuario.id for res in fila):
            raise ReservaNaoPermitidaError(
                f"Usuário '{usuario.id}' já possui reserva ativa para o livro '{livro.titulo}'."
            )

        exemplares_livres = livro.exemplares_disponiveis - len(fila)
        if exemplares_livres > 0:
            raise ReservaNaoPermitidaError(
                f"Livro '{livro.titulo}' possui {exemplares_livres} exemplar(es) disponível(is) "
                "para empréstimo imediato."
            )

        self._seq_reservas += 1
        reserva_id = f"RES-{self._seq_reservas:04d}"
        reserva = Reserva(
            reserva_id=reserva_id,
            usuario_id=usuario.id,
            isbn=livro.isbn,
            data_reserva=data_res,
        )
        fila.append(reserva)
        self._reservas[reserva.id] = reserva
        return reserva

    def cancelar_reserva(self, reserva_id: str) -> Reserva:
        reserva = self.obter_reserva(reserva_id)
        if not reserva.esta_ativa:
            raise ReservaNaoPermitidaError(
                f"Reserva '{reserva.id}' não está ativa (status atual: '{reserva.status.value}')."
            )
        chave_isbn = _normalizar_isbn(reserva.isbn)
        fila = self._filas_reserva[chave_isbn]
        reserva._cancelar()
        self._filas_reserva[chave_isbn] = deque(r for r in fila if r.id != reserva.id)
        return reserva

    def cancelar_reserva_usuario(self, usuario_id: str, isbn: str) -> Reserva:
        usuario = self.obter_usuario(usuario_id)
        livro = self.obter_livro(isbn)
        fila = self._filas_reserva[livro.isbn_normalizado]
        for reserva in fila:
            if reserva.usuario_id == usuario.id and reserva.esta_ativa:
                return self.cancelar_reserva(reserva.id)
        raise RegistroNaoEncontradoError(
            f"Nenhuma reserva ativa encontrada para o usuário '{usuario.id}' "
            f"e livro ISBN '{livro.isbn}'."
        )

    def obter_reserva(self, reserva_id: str) -> Reserva:
        chave = _validar_texto_nao_vazio(reserva_id, "ID da reserva")
        reserva = self._reservas.get(chave)
        if reserva is None:
            raise RegistroNaoEncontradoError(f"Reserva '{chave}' não encontrada.")
        return reserva

    def consultar_fila_reserva(self, isbn: str) -> List[Reserva]:
        livro = self.obter_livro(isbn)
        return list(self._filas_reserva[livro.isbn_normalizado])

    def obter_proximo_da_fila(self, isbn: str) -> Optional[Reserva]:
        livro = self.obter_livro(isbn)
        fila = self._filas_reserva[livro.isbn_normalizado]
        return fila[0] if fila else None

    def listar_reservas_usuario(
        self,
        usuario_id: str,
        apenas_ativas: bool = True,
    ) -> List[Reserva]:
        usuario = self.obter_usuario(usuario_id)
        return [
            res
            for res in self._reservas.values()
            if res.usuario_id == usuario.id and (not apenas_ativas or res.esta_ativa)
        ]

    # --- Multas ---

    def simular_multa(self, dias_atraso: int) -> Decimal:
        return self._calculadora_multa.calcular(dias_atraso)

    def consultar_multa_pendente(self, usuario_id: str) -> Decimal:
        usuario = self.obter_usuario(usuario_id)
        return usuario.multas_pendentes

    def consultar_situacao_multas(self, usuario_id: str) -> SituacaoMultas:
        usuario = self.obter_usuario(usuario_id)
        return SituacaoMultas(
            usuario_id=usuario.id,
            multas_pendentes=usuario.multas_pendentes,
            total_multas_pagas=usuario.total_multas_pagas,
            bloqueado_para_emprestimos=usuario.multas_pendentes > self._limite_bloqueio_multa,
            historico_pagamentos=usuario.historico_pagamentos,
        )

    def quitar_multas(
        self,
        usuario_id: str,
        valor: Optional[Union[Decimal, int, float, str]] = None,
        data_pagamento: Optional[date] = None,
    ) -> PagamentoMulta:
        usuario = self.obter_usuario(usuario_id)
        data_pag = _validar_data(data_pagamento, "Data do pagamento")
        self._seq_pagamentos += 1
        pagamento_id = f"PAG-{self._seq_pagamentos:04d}"
        try:
            return usuario._quitar_multa(
                pagamento_id=pagamento_id,
                valor=valor,
                data_pagamento=data_pag,
            )
        except Exception:
            self._seq_pagamentos -= 1
            raise


def _executar_demonstracao() -> None:
    biblioteca = Biblioteca()

    # 1. Cadastro de livros e consultas
    l1 = biblioteca.cadastrar_livro(
        "978-85-7522-563-9", "Python Fluente", "Luciano Ramalho", 2015, 1
    )
    l2 = biblioteca.cadastrar_livro(
        "978-85-359-0277-8", "Dom Casmurro", "Machado de Assis", 1899, 2
    )
    l3 = biblioteca.cadastrar_livro(
        "978-0-13-235088-4", "Código Limpo", "Robert C. Martin", 2009, 3
    )

    try:
        biblioteca.cadastrar_livro("9788575225639", "Duplicado", "Outro Autor", 2020, 1)
        raise AssertionError("Deveria impedir ISBN duplicado.")
    except RegistroDuplicadoError:
        pass

    assert biblioteca.buscar_livro_por_isbn("9788575225639") is l1
    assert biblioteca.buscar_livros_por_titulo("fluente") == [l1]
    assert biblioteca.buscar_livros_por_autor("machado") == [l2]
    assert biblioteca.buscar_livros_por_titulo("codigo") == [l3]

    # 2. Cadastro de usuários e políticas por perfil
    u_est = biblioteca.cadastrar_usuario("EST01", "Ana Clara", PerfilUsuario.ESTUDANTE)
    u_prof = biblioteca.cadastrar_usuario("PROF01", "Prof. Carlos", "professor")
    u_com = biblioteca.cadastrar_usuario("COM01", "João Silva", PerfilUsuario.COMUNIDADE)
    u_est2 = biblioteca.cadastrar_usuario("EST02", "Marina Souza", PerfilUsuario.ESTUDANTE)

    assert u_est.limite_emprestimos == 3 and u_est.prazo_emprestimo_dias == 14
    assert u_prof.limite_emprestimos == 5 and u_prof.prazo_emprestimo_dias == 30
    assert u_com.limite_emprestimos == 2 and u_com.prazo_emprestimo_dias == 7

    # 3. Controle de empréstimo e limite por perfil
    emp1 = biblioteca.emprestar_livro(u_com.id, l2.isbn, date(2026, 3, 1))
    assert emp1.data_prevista_devolucao == date(2026, 3, 8)
    assert l2.exemplares_disponiveis == 1

    biblioteca.emprestar_livro(u_com.id, l3.isbn, date(2026, 3, 1))
    try:
        biblioteca.emprestar_livro(u_com.id, l1.isbn, date(2026, 3, 1))
        raise AssertionError("Deveria respeitar o limite de 2 empréstimos para perfil comunidade.")
    except EmprestimoNaoPermitidoError:
        pass

    # 4. Fila de reserva FIFO, bloqueios e prioridade na devolução
    try:
        biblioteca.reservar_livro(u_prof.id, l1.isbn, date(2026, 3, 1))
        raise AssertionError("Não deve permitir reserva quando há exemplar disponível.")
    except ReservaNaoPermitidaError:
        pass

    emp_l1 = biblioteca.emprestar_livro(u_est.id, l1.isbn, date(2026, 3, 1))
    assert emp_l1.data_prevista_devolucao == date(2026, 3, 15)
    assert l1.exemplares_disponiveis == 0

    try:
        biblioteca.reservar_livro(u_est.id, l1.isbn, date(2026, 3, 2))
        raise AssertionError("Não deve permitir reservar livro já emprestado ao usuário.")
    except ReservaNaoPermitidaError:
        pass

    res1 = biblioteca.reservar_livro(u_prof.id, l1.isbn, date(2026, 3, 2))
    try:
        biblioteca.reservar_livro(u_prof.id, l1.isbn, date(2026, 3, 2))
        raise AssertionError("Não deve permitir reserva duplicada simultânea.")
    except ReservaNaoPermitidaError:
        pass

    res2 = biblioteca.reservar_livro(u_est2.id, l1.isbn, date(2026, 3, 3))
    assert biblioteca.consultar_fila_reserva(l1.isbn) == [res1, res2]

    biblioteca.devolver_livro(emp_l1.id, date(2026, 3, 10))
    assert l1.exemplares_disponiveis == 1
    assert emp_l1.status == StatusEmprestimo.DEVOLVIDO

    try:
        biblioteca.emprestar_livro(u_est2.id, l1.isbn, date(2026, 3, 11))
        raise AssertionError("Segundo usuário da fila não pode furar prioridade do primeiro.")
    except EmprestimoNaoPermitidoError:
        pass

    biblioteca.cancelar_reserva(res1.id)
    assert res1.status == StatusReserva.CANCELADA
    assert biblioteca.obter_proximo_da_fila(l1.isbn) is res2

    try:
        biblioteca.emprestar_livro(u_est.id, l1.isbn, date(2026, 3, 11))
        raise AssertionError("Usuário fora da fila não pode retirar exemplar reservado.")
    except EmprestimoNaoPermitidoError:
        pass

    biblioteca.emprestar_livro(u_est2.id, l1.isbn, date(2026, 3, 12))
    assert res2.status == StatusReserva.CONCLUIDA
    assert biblioteca.consultar_fila_reserva(l1.isbn) == []
    assert l1.exemplares_disponiveis == 0

    # 5. Cálculo progressivo de multas, bloqueio, consulta e quitação
    biblioteca.devolver_livro(emp1.id, date(2026, 3, 26))  # 18 dias de atraso
    assert emp1.dias_atraso == 18
    assert emp1.multa_gerada == Decimal("52.50")  # 5*1.50 + 10*3.00 + 3*5.00
    assert biblioteca.simular_multa(60) == Decimal("150.00")  # Teto máximo padrão
    assert biblioteca.consultar_multa_pendente(u_com.id) == Decimal("52.50")

    try:
        biblioteca.emprestar_livro(u_com.id, l2.isbn, date(2026, 3, 27))
        raise AssertionError("Usuário com multa pendente deve ficar bloqueado.")
    except EmprestimoNaoPermitidoError:
        pass

    pag1 = biblioteca.quitar_multas(u_com.id, "20.00", date(2026, 3, 27))
    assert pag1.saldo_restante == Decimal("32.50")

    try:
        biblioteca.emprestar_livro(u_com.id, l2.isbn, date(2026, 3, 27))
        raise AssertionError("Saldo residual de multa deve manter bloqueio.")
    except EmprestimoNaoPermitidoError:
        pass

    pag2 = biblioteca.quitar_multas(u_com.id, data_pagamento=date(2026, 3, 28))
    assert pag2.valor_pago == Decimal("32.50")
    assert pag2.saldo_restante == _ZERO

    situacao = biblioteca.consultar_situacao_multas(u_com.id)
    assert not situacao.bloqueado_para_emprestimos
    assert situacao.total_multas_pagas == Decimal("52.50")
    assert len(situacao.historico_pagamentos) == 2

    biblioteca.emprestar_livro(u_com.id, l2.isbn, date(2026, 3, 28))
    assert l2.exemplares_disponiveis == 1

    print("Sistema de Gestão de Biblioteca verificado com sucesso.")
    print(f"Livros cadastrados: {len(biblioteca.listar_livros())}")
    print(f"Usuários cadastrados: {len(biblioteca.listar_usuarios())}")
    print(f"Empréstimos ativos: {len(biblioteca.listar_emprestimos_ativos())}")
    print(f"Multas quitadas por {u_com.nome}: R$ {situacao.total_multas_pagas:.2f}")


if __name__ == "__main__":
    _executar_demonstracao()
