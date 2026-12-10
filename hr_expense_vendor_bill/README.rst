=======================
HR Expense Vendor Bill
=======================

Modulo Odoo 18 con flujo de factura de proveedor para gastos con factura. (flujo W)

Que anade
---------

- Campo `Tipo de documento`: `Gasto` / `Factura`.
- Datos de factura: proveedor, numero, fecha y observaciones.
- Ajuste: diario miscelaneo para lineas de tipo `Gasto`.

Flujo
-----

- `Factura`:

  - exige proveedor y numero antes de enviar;
  - crea factura de proveedor en borrador;
  - copia adjuntos del gasto a la factura sin duplicados;
  - pasa las observaciones a la narracion.

- `Gasto`:

  - crea un asiento `entry` en diario miscelaneo.

- Aprobacion:

  - conserva el flujo estandar de envio/aprobacion;
  - no auto-aprueba por si mismo.

Notas
-----

- Agrupa gastos de factura por modo de pago, proveedor y numero.
- Las facturas de proveedor se quedan en borrador; los asientos/pagos si se publican.

Cambios en 18.0
---------------

- El flujo de `hr.expense` cambio en 17.0: `reference` desaparecio, `total_amount`
  paso a ser el total en moneda de la compania (antes `total_amount_company`) y
  `total_amount_currency` el total en la moneda del gasto (antes `total_amount`).
  Los campos de factura del modulo se anaden ahora junto a `vendor_id` en el
  formulario del gasto.
- `hr.expense.sheet` ya no tiene `bank_journal_id` ni `journal_displayed_id`: el
  diario se calcula en `journal_id` a partir del diario de empleado
  (`employee_journal_id`) o de la linea de metodo de pago
  (`payment_method_line_id`). El modulo mantiene `journal_id` apuntando al diario
  de gastos tambien para los informes de tipo `Factura` pagados por la compania,
  y la vista muestra `employee_journal_id` en ese caso.
- `action_sheet_move_create()` desaparecio: los asientos se crean al aprobar
  (`_do_approve()` -> `_do_create_moves()`) y se publican con el boton
  `action_sheet_move_post()` (publicar asientos). El modulo sobreescribe
  `_check_can_create_move()` (validaciones), `_do_create_moves()` (que asiento se
  crea para cada tipo de documento) y `action_sheet_move_post()` (las facturas de
  proveedor no se publican desde el informe, solo desde Contabilidad).
- La creacion de asientos y pagos usa la API nueva de impuestos
  (`_prepare_base_line_for_taxes_computation`, `_add_tax_details_in_base_lines`,
  `_round_base_lines_tax_details`, `_add_accounting_data_in_base_lines_tax_details`
  y `_prepare_tax_lines`) y `hr.expense.sheet._prepare_bills_vals()` (antes
  `_prepare_bill_vals()`).
- La copia de adjuntos del gasto a la factura y el adjunto principal ya los hace
  el core en `_do_create_moves()`, asi que el modulo no los duplica.
- `_get_expense_account_destination()` vive ahora en `hr.expense.sheet` y usa
  `employee.work_contact_id`, por lo que el override del modulo en `hr.expense`
  ya no es necesario.
- Estados: un informe de tipo `Factura` se queda en `Aprobado` mientras su factura
  este en borrador (el estado del informe se calcula a partir de sus asientos);
  antes el modulo forzaba el estado `Publicado`. Al publicar la factura desde
  Contabilidad el informe pasa a `Publicado`.
