/**
 * Formulario de factura de compra (purchaseForm.ts) con entradas adversariales:
 * importes ambiguos en es/fr, base del proveedor que no cuadra, líneas vacías, cambio de
 * idioma con lo escrito a medias y extremos de cantidad, precio y descuento.
 */
import { describe, expect, it } from 'vitest';
import i18n from '../i18n';
import { toStoredAmount } from '../format/amountInput';
import {
  emptyPurchaseForm,
  emptyPurchaseLine,
  formToPurchaseInput,
  liveLineAmount,
  liveTotals,
  type PurchaseFormValues,
  type PurchaseLineValues,
  validatePurchaseForm,
} from './purchaseForm';

const ES = 'es-GQ';
const FR = 'fr-GQ';

function ctx(locale = ES, decimals = 0) {
  return {
    t: i18n.getFixedT('es'),
    locale,
    decimals,
    today: '2026-12-11',
    hasDefaultAccount: true,
  };
}

function line(overrides: Partial<PurchaseLineValues> = {}): PurchaseLineValues {
  return {
    ...emptyPurchaseLine(),
    description: 'Papel',
    quantity: '1',
    unitPrice: '1000',
    ...overrides,
  };
}

function form(overrides: Partial<PurchaseFormValues> = {}): PurchaseFormValues {
  return {
    ...emptyPurchaseForm(),
    supplierId: '2',
    supplierText: 'Distribuciones Bata SL',
    supplierInvoiceNumber: 'DB-1',
    supplierInvoiceDate: '2026-12-10',
    supplierTotal: '1000',
    lines: [line()],
    ...overrides,
  };
}

const validate = (values: PurchaseFormValues, c = ctx()) =>
  validatePurchaseForm(values, c, { withNotes: true });

describe('formulario de compra: importes ambiguos y de otro idioma', () => {
  it('«1,500» y «1.500» en la base: nunca 1,5 ni 1500 en silencio (es y fr, EUR)', () => {
    for (const locale of [ES, FR]) {
      for (const text of ['1,500', '1.500']) {
        const errors = validate(form({ supplierTotal: text }), ctx(locale, 2));
        expect(errors.header.supplierTotal, `${locale} ${text}`).toBe(
          i18n.t('purchases.form.errors.ambiguous'),
        );
      }
    }
  });

  it('cantidad y precio con 3 decimales tras una coma o un punto: ambiguos, no 1000 veces más', () => {
    for (const locale of [ES, FR]) {
      const errors = validate(
        form({ lines: [line({ quantity: '1,500', unitPrice: '2.500' })] }),
        ctx(locale),
      );
      expect(errors.lines[0]?.quantity).toBe(i18n.t('purchases.form.errors.ambiguous'));
      expect(errors.lines[0]?.unitPrice).toBe(i18n.t('purchases.form.errors.ambiguous'));
      // Y la suma en vivo no cuenta esa línea.
      expect(liveTotals(form({ lines: [line({ quantity: '1,500' })] }), locale, 0).complete).toBe(
        false,
      );
    }
  });

  it('cambio de idioma a medias: lo escrito en francés «1.000» no pasa a ser mil en español', () => {
    const stored = toStoredAmount('1.000', FR, 0);
    const values = form({ supplierTotal: stored });
    expect(validate(values, ctx(ES)).header.supplierTotal).toBe(
      i18n.t('purchases.form.errors.ambiguous'),
    );
    expect(liveTotals(values, ES, 0).supplierTotal).toBeNull();
  });

  it('cambio de idioma a medias: un valor ya leído («1.837.500» en es) vale lo mismo en fr', () => {
    const stored = toStoredAmount('1.837.500', ES, 0);
    expect(stored).toBe('1837500');
    const values = form({ supplierTotal: stored, lines: [line({ unitPrice: stored })] });
    expect(liveTotals(values, FR, 0)).toMatchObject({
      linesTotal: '1837500',
      supplierTotal: '1837500',
      mismatch: false,
    });
    expect(formToPurchaseInput(values, FR, 0, true).supplierTotal).toBe('1837500');
  });

  it('decimales en XAF en la base: error de decimales, nunca redondeo', () => {
    const errors = validate(form({ supplierTotal: '1000,5' }));
    expect(errors.header.supplierTotal).toBeDefined();
    expect(formToPurchaseInput(form({ supplierTotal: '1000,5' }), ES, 0, true).supplierTotal).toBe(
      '',
    );
  });
});

describe('formulario de compra: base del proveedor y suma de líneas', () => {
  it('base que no cuadra por una unidad: aviso de descuadre', () => {
    expect(liveTotals(form({ supplierTotal: '1001' }), ES, 0).mismatch).toBe(true);
    expect(liveTotals(form({ supplierTotal: '1000' }), ES, 0).mismatch).toBe(false);
  });

  it('no avisa de descuadre mientras falte alguna línea por calcular', () => {
    const values = form({ lines: [line(), line({ unitPrice: '' })], supplierTotal: '5' });
    expect(liveTotals(values, ES, 0)).toMatchObject({ complete: false, mismatch: false });
  });

  it('redondeo por línea (mitad arriba) antes de sumar: 3 líneas de 0,5 XAF suman 3, no 2', () => {
    const half = line({ unitPrice: '0.5' });
    const values = form({ lines: [half, { ...half }, { ...half }], supplierTotal: '3' });
    expect(liveTotals(values, ES, 0)).toMatchObject({ linesTotal: '3', mismatch: false });
  });

  it('base cero o «0,00»: error (debe ser mayor que cero)', () => {
    for (const text of ['0', '0,00', '000']) {
      expect(validate(form({ supplierTotal: text }), ctx(ES, 2)).header.supplierTotal).toBe(
        i18n.t('purchases.form.errors.basePositive'),
      );
    }
  });

  it('base negativa o con signo: error, nunca se envía', () => {
    for (const text of ['-1000', '+1000', '−1000']) {
      expect(validate(form({ supplierTotal: text })).header.supplierTotal).toBeDefined();
    }
  });

  it('base con más de 18 cifras enteras: demasiado grande', () => {
    expect(validate(form({ supplierTotal: '1'.repeat(19) })).header.supplierTotal).toBe(
      i18n.t('purchases.form.errors.tooLarge'),
    );
  });
});

describe('formulario de compra: líneas', () => {
  it('línea completamente vacía: pide descripción y precio; cantidad por defecto 1', () => {
    const errors = validate(form({ lines: [emptyPurchaseLine()] }));
    expect(errors.lines[0]).toMatchObject({
      description: i18n.t('purchases.form.errors.descriptionRequired'),
      unitPrice: i18n.t('purchases.form.errors.priceRequired'),
    });
    expect(errors.lines[0]?.quantity).toBeUndefined();
  });

  it('descripción solo con espacios o con caracteres de control/bidi: error', () => {
    for (const description of ['   ', 'Papel\u0000', 'Papel\u202E', 'Pa\u200Bpel']) {
      expect(
        validate(form({ lines: [line({ description })] })).lines[0]?.description,
        JSON.stringify(description),
      ).toBeDefined();
    }
  });

  it('cantidad 0 o «0,0000»: error; precio 0: válido (línea de importe 0)', () => {
    expect(validate(form({ lines: [line({ quantity: '0' })] })).lines[0]?.quantity).toBe(
      i18n.t('purchases.form.errors.quantityPositive'),
    );
    expect(validate(form({ lines: [line({ quantity: '0,0000' })] })).lines[0]?.quantity).toBe(
      i18n.t('purchases.form.errors.quantityPositive'),
    );
    expect(validate(form({ lines: [line({ unitPrice: '0' })] })).lines[0]).toBeUndefined();
  });

  it('descuento 100 % válido (importe 0); 100,01 % error y la suma en vivo no lo cuenta', () => {
    expect(validate(form({ lines: [line({ discountPercent: '100' })] })).lines[0]).toBeUndefined();
    expect(liveLineAmount(line({ discountPercent: '100' }), ES, 0)).toBe('0');
    expect(
      validate(form({ lines: [line({ discountPercent: '100,01' })] })).lines[0]?.discountPercent,
    ).toBe(i18n.t('purchases.form.errors.discountRange'));
    expect(liveLineAmount(line({ discountPercent: '100,01' }), ES, 0)).toBeNull();
  });

  it('descuento con 3 decimales o negativo: error', () => {
    expect(
      validate(form({ lines: [line({ discountPercent: '12,5000' })] })).lines[0]?.discountPercent,
    ).toBeUndefined();
    expect(
      validate(form({ lines: [line({ discountPercent: '12,3456' })] })).lines[0]?.discountPercent,
    ).toBeDefined();
    expect(
      validate(form({ lines: [line({ discountPercent: '-5' })] })).lines[0]?.discountPercent,
    ).toBeDefined();
  });

  it('cantidad de 15 cifras enteras o precio de 17: demasiado grande (QUANTITY_RE/PRICE_RE)', () => {
    expect(validate(form({ lines: [line({ quantity: '1'.repeat(15) })] })).lines[0]?.quantity).toBe(
      i18n.t('purchases.form.errors.tooLarge'),
    );
    expect(
      validate(form({ lines: [line({ quantity: '9'.repeat(14) })] })).lines[0],
    ).toBeUndefined();
    expect(
      validate(form({ lines: [line({ unitPrice: '1'.repeat(17) })] })).lines[0]?.unitPrice,
    ).toBe(i18n.t('purchases.form.errors.tooLarge'));
  });

  it('una entrada rara en cualquier campo de importe nunca rompe la suma en vivo', () => {
    const weird = ['-1', '1e3', 'NaN', '١٢', '1,2,3', '..', ' ', '\u202E5', '99999999999999999999'];
    for (const text of weird) {
      for (const field of ['quantity', 'unitPrice', 'discountPercent'] as const) {
        const values = form({ lines: [line({ [field]: text })] });
        expect(() => liveTotals(values, ES, 0), `${field}=${text}`).not.toThrow();
        expect(() => validate(values), `${field}=${text}`).not.toThrow();
      }
    }
  });

  // DEFECTO (MEDIA): el formulario no avisa de que el importe de una línea o el total
  // superan el máximo del backend (accounting.MAX_AMOUNT = 1e18 − 0,01;
  // purchase_services.py «el importe supera el máximo admitido»). Con cantidad y precio
  // en sus máximos (14 y 16 cifras) la validación del navegador da la línea por buena y
  // la suma en vivo muestra un importe de 30 cifras que el servidor rechazará.
  it('importe de línea por encima del máximo del backend: error en el navegador', () => {
    const values = form({
      supplierTotal: '1',
      lines: [line({ quantity: '9'.repeat(14), unitPrice: '9'.repeat(16) })],
    });
    expect(validate(values).lines[0]).toBeDefined();
  });

  it('el cuerpo lleva los valores leídos (canónicos) y sin descuento si está vacío', () => {
    const values = form({
      supplierTotal: '1.500.000',
      lines: [line({ quantity: '2,5', unitPrice: '1.600.000', discountPercent: '' })],
    });
    const input = formToPurchaseInput(values, ES, 0, false);
    expect(input).toMatchObject({ supplierTotal: '1500000', notes: null });
    expect(input.lines[0]).toMatchObject({
      quantity: '2.5',
      unitPrice: '1600000',
      discountPercent: '',
    });
  });
});
