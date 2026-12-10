========================
HR Expense Document Type
========================

Modulo Odoo 18 para distinguir entre gasto contable y gasto con factura. (flujo F)

Que anade
---------

- Campo `Tipo de documento`: `Gasto` / `Factura`.
- Datos de factura: proveedor, numero, fecha y observaciones.
- Ajustes:

  - tipo de documento por defecto;
  - diario miscelaneo para gastos de tipo `Gasto`.

Flujo
-----

- `Gasto` + pago de empleado:

  - agrupa en un parte homogeneo;
  - crea un asiento `entry` en el diario configurado;
  - usa la cuenta acreedora del empleado/partner asociado.

- `Factura`:

  - crea factura de proveedor en borrador;
  - mueve proveedor, numero y fecha a `account.move`;
  - copia adjuntos desde `hr.expense` sin duplicarlos;
  - agrupa por proveedor y numero de factura cuando aplica.

Notas
-----

- No mezcla tipos distintos en el mismo parte para gastos de empleado.
- Si falta el diario de `Gasto`, no deja contabilizar.

Cambios en 18.0
---------------

- El flujo de partes de gasto cambio en Odoo 18: al **aprobar** un parte se
  crean sus asientos en borrador y el boton `Post Journal Entries` los
  contabiliza. El modulo crea el asiento miscelaneo de los partes de tipo
  `Gasto` en ese momento (en 16.0 se creaba al pulsar el boton de
  contabilizar) y al contabilizar el parte deja las facturas de proveedor de
  los partes de tipo `Factura` **en borrador**, para que contabilidad las
  revise y las publique, como en 16.0. Por eso un parte de tipo `Factura`
  permanece en estado `Aprobado` hasta que se publica la factura.
- El estado, el importe residual y el estado de pago del parte en 18.0 son
  calculados por Odoo a partir de sus asientos, asi que el modulo ya no los
  escribe a mano.
- `hr.expense.reference` desaparecio en 18.0, por lo que los datos de factura
  se muestran a continuacion de la fecha del gasto en el formulario.
- Los campos de importe del gasto se renombraron en 18.0: el total en moneda
  de la compania es `total_amount` (antes `total_amount_company`) y el total en
  la moneda del gasto es `total_amount_currency` (antes `total_amount`).
- La direccion del empleado usada como contacto es `work_contact_id` (antes
  `address_home_id`).
- Se corrigio la clave del parametro del diario de `Gasto`: los ajustes
  guardaban `hr.expense.entry_journal_id` pero el modulo leia
  `hr_expense.entry_journal_id`, con lo que el diario configurado en los
  ajustes nunca se tenia en cuenta.
