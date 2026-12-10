import unittest

from app.validators import (
    formatar_cartao_sus,
    formatar_cpf,
    normalize_digits,
    validar_cartao_sus,
    validar_cpf,
)


def gerar_cns_definitivo(pis11: str) -> str:
    soma = sum(int(pis11[i]) * (15 - i) for i in range(11))
    resto = soma % 11
    dv = 11 - resto
    if dv == 11:
        dv = 0
    if dv == 10:
        soma += 2
        dv = 11 - (soma % 11)
        return f'{pis11}001{dv}'
    return f'{pis11}000{dv}'


def gerar_cns_provisorio(base14: str) -> str:
    soma14 = sum(int(base14[i]) * (15 - i) for i in range(14))
    for digito in range(10):
        if (soma14 + digito) % 11 == 0:
            return base14 + str(digito)
    # Ajusta o penúltimo dígito (peso 2) caso o resto exija dígito 10
    prefix13 = base14[:13]
    penultimo = (int(base14[13]) + 1) % 10
    nova_base14 = f'{prefix13}{penultimo}'
    soma14 = sum(int(nova_base14[i]) * (15 - i) for i in range(14))
    for digito in range(10):
        if (soma14 + digito) % 11 == 0:
            return nova_base14 + str(digito)
    raise RuntimeError('Não foi possível gerar CNS provisório válido.')


class TestValidators(unittest.TestCase):
    def test_normalize_digits(self):
        self.assertEqual(normalize_digits('529.982.247-25'), '52998224725')
        self.assertEqual(normalize_digits('700 0000 0000 0001'), '700000000000001')
        self.assertEqual(normalize_digits(None), '')
        self.assertEqual(normalize_digits(''), '')

    def test_formatar_cpf_e_cartao_sus(self):
        self.assertEqual(formatar_cpf('52998224725'), '529.982.247-25')
        self.assertEqual(formatar_cpf('123'), '123')
        self.assertEqual(formatar_cpf(None), '')

        cns = gerar_cns_provisorio('70000000000001')
        self.assertEqual(
            formatar_cartao_sus(cns),
            f'{cns[:3]} {cns[3:7]} {cns[7:11]} {cns[11:]}',
        )
        self.assertEqual(formatar_cartao_sus('12345'), '12345')
        self.assertEqual(formatar_cartao_sus(None), '')

    def test_validar_cpf(self):
        self.assertTrue(validar_cpf('52998224725'))
        self.assertTrue(validar_cpf('529.982.247-25'))
        self.assertFalse(validar_cpf('52998224726'))
        self.assertFalse(validar_cpf('11111111111'))
        self.assertFalse(validar_cpf('123456'))
        self.assertFalse(validar_cpf(''))
        self.assertFalse(validar_cpf(None))

    def test_validar_cartao_sus_definitivo(self):
        # Caso padrão (dv != 10 e dv != 11)
        cns_normal = gerar_cns_definitivo('12345678901')
        self.assertTrue(validar_cartao_sus(cns_normal))
        self.assertTrue(validar_cartao_sus(formatar_cartao_sus(cns_normal)))

        # Caso dv == 0 (resto == 0 -> dv 11 -> 0)
        cns_dv0 = None
        for n in range(100):
            pis = f'100000000{n:02d}'
            soma = sum(int(pis[i]) * (15 - i) for i in range(11))
            if soma % 11 == 0:
                cns_dv0 = gerar_cns_definitivo(pis)
                break
        self.assertIsNotNone(cns_dv0)
        self.assertTrue(validar_cartao_sus(cns_dv0))

        # Caso dv == 10 (sufixo 001 + dv)
        cns_001 = None
        for n in range(100):
            pis = f'200000000{n:02d}'
            cns = gerar_cns_definitivo(pis)
            if cns[11:14] == '001':
                cns_001 = cns
                break
        self.assertIsNotNone(cns_001)
        self.assertTrue(validar_cartao_sus(cns_001))
        self.assertFalse(validar_cartao_sus(cns_001[:-1] + ('0' if cns_001[-1] != '0' else '1')))

    def test_validar_cartao_sus_provisorio_e_invalidos(self):
        for prefix in ('7', '8', '9'):
            cns_prov = gerar_cns_provisorio(f'{prefix}0000000000001')
            self.assertTrue(validar_cartao_sus(cns_prov))

        for bad_prefix in ('0', '3', '4', '5', '6'):
            self.assertFalse(validar_cartao_sus(f'{bad_prefix}00000000000001'))

        self.assertFalse(validar_cartao_sus('700000000000000'))
        self.assertFalse(validar_cartao_sus('777777777777777'))
        self.assertFalse(validar_cartao_sus('12345'))
        self.assertFalse(validar_cartao_sus(''))
        self.assertFalse(validar_cartao_sus(None))


if __name__ == '__main__':
    unittest.main()
