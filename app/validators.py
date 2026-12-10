def normalize_digits(value: str | None) -> str:
    """Remove caracteres não numéricos de uma string."""
    return ''.join(ch for ch in (value or '') if ch.isdigit())


def formatar_cpf(cpf: str | None) -> str:
    """Formata um CPF de 11 dígitos como 000.000.000-00."""
    digits = normalize_digits(cpf)
    if len(digits) == 11:
        return f'{digits[:3]}.{digits[3:6]}.{digits[6:9]}-{digits[9:]}'
    return cpf or ''


def formatar_cartao_sus(cartao_sus: str | None) -> str:
    """Formata um Cartão SUS de 15 dígitos como 000 0000 0000 0000."""
    digits = normalize_digits(cartao_sus)
    if len(digits) == 15:
        return f'{digits[:3]} {digits[3:7]} {digits[7:11]} {digits[11:]}'
    return cartao_sus or ''


def validar_cpf(cpf: str | None) -> bool:
    """Valida CPF pelos dígitos verificadores oficiais."""
    digits = normalize_digits(cpf)
    if len(digits) != 11 or digits == digits[0] * 11:
        return False
    numeros = [int(d) for d in digits]
    for i in range(9, 11):
        soma = sum(numeros[j] * (i + 1 - j) for j in range(0, i))
        digito = 11 - (soma % 11)
        if digito >= 10:
            digito = 0
        if numeros[i] != digito:
            return False
    return True


def validar_cartao_sus(cartao_sus: str | None) -> bool:
    """Valida o Cartão Nacional de Saúde (CNS) segundo a regra oficial do Ministério da Saúde."""
    cartao = normalize_digits(cartao_sus)
    if len(cartao) != 15 or cartao == cartao[0] * 15:
        return False

    primeiro_digito = cartao[0]
    if primeiro_digito in ('1', '2'):
        pis = cartao[:11]
        soma = sum(int(pis[i]) * (15 - i) for i in range(11))
        resto = soma % 11
        dv = 11 - resto
        if dv == 11:
            dv = 0
        if dv == 10:
            soma += 2
            resto = soma % 11
            dv = 11 - resto
            resultado = f'{pis}001{dv}'
        else:
            resultado = f'{pis}000{dv}'
        return cartao == resultado

    if primeiro_digito in ('7', '8', '9'):
        soma = sum(int(cartao[i]) * (15 - i) for i in range(15))
        return soma % 11 == 0

    return False
