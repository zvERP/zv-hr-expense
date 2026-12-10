from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_is_zero
from odoo.tools.misc import clean_context, format_date


ENTRY_JOURNAL_PARAM = "hr_expense.entry_journal_id"


class HrExpense(models.Model):
    _inherit = "hr.expense"

    expense_document_type = fields.Selection(
        selection=[("invoice", "Factura"), ("entry", "Gasto")],
        string="Tipo de documento",
        default="entry",
        required=True,
        tracking=True,
        help="Factura: crea factura proveedor. Gasto: crea asiento contable en diario miscelaneo.",
    )
    invoice_partner_id = fields.Many2one(
        "res.partner",
        string="Proveedor factura",
        tracking=True,
    )
    invoice_number = fields.Char(
        string="Nº factura",
        tracking=True,
    )
    invoice_date_manual = fields.Date(
        string="Fecha factura",
        tracking=True,
    )
    invoice_notes = fields.Text(
        string="Observaciones factura",
        tracking=True,
    )

    def _check_invoice_required_fields(self):
        errors = []
        for expense in self.filtered(
            lambda exp: exp.expense_document_type == "invoice"
        ):
            missing = []
            if not expense.invoice_partner_id:
                missing.append(_("supplier"))
            if not (expense.invoice_number or "").strip():
                missing.append(_("invoice number"))
            if missing:
                errors.append(
                    _(
                        "- %(expense)s: missing %(fields)s",
                        expense=expense.display_name,
                        fields=", ".join(missing),
                    )
                )

        if errors:
            raise UserError(
                _(
                    "Invoice-type expenses require Supplier and Invoice Number:\n%(errors)s",
                    errors="\n".join(errors),
                )
            )

    def action_submit_expenses(self):
        self._check_invoice_required_fields()
        return super().action_submit_expenses()

    def _get_default_expense_sheet_values(self):
        expenses_with_amount = self.filtered(
            lambda expense: not float_is_zero(
                expense.total_amount,
                precision_rounding=expense.company_currency_id.rounding,
            )
        )

        if any(
            expense.state != "draft" or expense.sheet_id
            for expense in expenses_with_amount
        ):
            raise UserError(_("You cannot report twice the same line!"))
        if not expenses_with_amount:
            raise UserError(_("You cannot report the expenses without amount!"))
        if len(self.company_id) != 1:
            raise UserError(
                _(
                    "You cannot report expenses for different companies in the same report."
                )
            )
        if len(expenses_with_amount.mapped("employee_id")) != 1:
            raise UserError(
                _(
                    "You cannot report expenses for different employees in the same report."
                )
            )
        if any(not expense.product_id for expense in expenses_with_amount):
            raise UserError(_("You can not create report without category."))

        grouped_expenses = {}
        for expense in expenses_with_amount:
            doc_type_key = expense.expense_document_type
            if doc_type_key == "invoice":
                key = (
                    expense.payment_mode,
                    doc_type_key,
                    expense.invoice_partner_id.id or False,
                    (expense.invoice_number or "").strip() or False,
                )
            else:
                key = (expense.payment_mode, doc_type_key)
            grouped_expenses.setdefault(key, self.env["hr.expense"])
            grouped_expenses[key] |= expense

        values = []
        for key, todo in grouped_expenses.items():
            payment_mode = key[0]
            doc_type = key[1]
            paid_by = "company" if payment_mode == "company_account" else "employee"
            doc_label = dict(self._fields["expense_document_type"].selection).get(
                doc_type, doc_type
            )

            if len(grouped_expenses) > 1:
                sheet_name = _(
                    "New Expense Report, paid by %(paid_by)s (%(doc_type)s)",
                    paid_by=paid_by,
                    doc_type=doc_label,
                )
            else:
                sheet_name = False

            if len(todo) == 1:
                sheet_name = todo.name
            else:
                dates = todo.mapped("date")
                if False not in dates:
                    min_date = format_date(self.env, min(dates))
                    max_date = format_date(self.env, max(dates))
                    if min_date == max_date:
                        sheet_name = min_date
                    else:
                        sheet_name = _(
                            "%(date_from)s - %(date_to)s",
                            date_from=min_date,
                            date_to=max_date,
                        )

            values.append(
                {
                    "company_id": self.company_id.id,
                    "employee_id": self[0].employee_id.id,
                    "name": sheet_name,
                    "expense_line_ids": [Command.set(todo.ids)],
                    "state": "draft",
                }
            )
        return values


class HrExpenseSheet(models.Model):
    _inherit = "hr.expense.sheet"

    use_invoice_journal = fields.Boolean(
        compute="_compute_use_invoice_journal",
    )

    def _get_entry_journal(self):
        self.ensure_one()
        journal_id = (
            self.env["ir.config_parameter"].sudo().get_param(ENTRY_JOURNAL_PARAM)
        )
        if not journal_id:
            return self.env["account.journal"]
        return self.env["account.journal"].browse(int(journal_id)).exists()

    @api.depends("payment_mode", "expense_line_ids.expense_document_type")
    def _compute_use_invoice_journal(self):
        for sheet in self:
            sheet.use_invoice_journal = sheet._is_invoice_sheet()

    @api.depends("expense_line_ids.expense_document_type")
    def _compute_journal_id(self):
        super()._compute_journal_id()
        for sheet in self:
            if sheet._is_invoice_sheet():
                # Invoice-type reports always use the expense journal, whatever the payment mode.
                sheet.journal_id = sheet.employee_journal_id

    def _is_entry_sheet(self):
        self.ensure_one()
        if self.payment_mode != "own_account":
            return False
        types = self.expense_line_ids.mapped("expense_document_type")
        return len(types) == 1 and types[0] == "entry"

    def _is_invoice_sheet(self):
        self.ensure_one()
        types = self.expense_line_ids.mapped("expense_document_type")
        return len(types) == 1 and types[0] == "invoice"

    def _check_invoice_required_fields(self):
        self.ensure_one()
        self.expense_line_ids._check_invoice_required_fields()

    @api.constrains("expense_line_ids")
    def _check_expense_document_type(self):
        for sheet in self:
            if len(sheet.expense_line_ids.mapped("expense_document_type")) > 1:
                raise ValidationError(
                    _("Expenses in the same report must have the same document type.")
                )

    def action_submit_sheet(self):
        for sheet in self:
            sheet._check_invoice_required_fields()
        return super().action_submit_sheet()

    def _check_can_create_move(self):
        super()._check_can_create_move()
        for sheet in self:
            sheet._check_invoice_required_fields()
        if any(
            sheet._is_entry_sheet() and not sheet._get_entry_journal() for sheet in self
        ):
            raise UserError(
                _(
                    "Please specify an Expense Entry Journal in settings in order to generate accounting entries."
                )
            )
        if any(
            sheet.payment_mode == "company_account" and not sheet.payment_method_line_id
            for sheet in self
            if not sheet._is_invoice_sheet() and not sheet._is_entry_sheet()
        ):
            raise UserError(
                _(
                    "Please specify a payment method in order to generate accounting entries."
                )
            )

    def _get_entry_reference(self):
        self.ensure_one()
        date_value = max(
            self.expense_line_ids.mapped("date")
        ) or fields.Date.context_today(self)
        if isinstance(date_value, str):
            date_value = fields.Date.from_string(date_value)
        date_compact = fields.Date.to_string(date_value).replace("-", "")
        return f"GASTOS {self.employee_id.name} {date_compact}"

    def _get_invoice_reference(self):
        self.ensure_one()
        return _("@gastos %(employee)s con factura", employee=self.employee_id.name)

    def _get_employee_fallback_partner(self):
        self.ensure_one()
        employee = self.employee_id.sudo()
        return (
            employee.work_contact_id.commercial_partner_id
            or employee.user_partner_id.commercial_partner_id
            or self.company_id.partner_id.commercial_partner_id
        ).with_company(self.company_id)

    def _prepare_entry_vals(self):
        self.ensure_one()
        entry_journal = self._get_entry_journal()
        if not entry_journal:
            raise UserError(_("Please set an Expense Entry Journal in Settings."))
        if entry_journal.type != "general":
            raise UserError(_("Expense Entry Journal must be of type Miscellaneous."))
        if entry_journal.company_id != self.company_id:
            raise UserError(
                _(
                    "Expense Entry Journal company must match the expense report company."
                )
            )

        account_tax = self.env["account.tax"]
        currency = self.company_id.currency_id
        entry_ref = self._get_entry_reference()
        move_lines = []

        for expense in self.expense_line_ids:
            expense_name = expense.name.split("\n")[0][:64]
            line_name = f"{entry_ref}: {expense_name}"

            base_line = expense._prepare_base_line_for_taxes_computation(
                price_unit=expense.total_amount,
                quantity=1.0,
                currency_id=currency,
                rate=1.0,
                account_id=expense._get_base_account(),
            )
            base_lines = [base_line]
            account_tax._add_tax_details_in_base_lines(base_lines, expense.company_id)
            account_tax._round_base_lines_tax_details(base_lines, expense.company_id)
            account_tax._add_accounting_data_in_base_lines_tax_details(
                base_lines, expense.company_id
            )
            tax_results = account_tax._prepare_tax_lines(base_lines, expense.company_id)

            total_tax_line_balance = 0.0
            tax_repartition_line = self.env["account.tax.repartition.line"]
            for tax_line_data in tax_results["tax_lines_to_add"]:
                tax_line_balance = currency.round(tax_line_data["balance"])
                total_tax_line_balance += tax_line_balance
                tax_name = tax_repartition_line.browse(
                    tax_line_data["tax_repartition_line_id"]
                ).tax_id.name
                move_lines.append(
                    {
                        **tax_line_data,
                        "name": f"{entry_ref}: {tax_name}",
                        "expense_id": expense.id,
                        "balance": tax_line_balance,
                    }
                )

            base_line_values = tax_results["base_lines_to_update"][0][1]
            move_lines.append(
                {
                    "name": line_name,
                    "account_id": base_line["account_id"].id,
                    "product_id": base_line["product_id"].id,
                    "analytic_distribution": base_line["analytic_distribution"],
                    "expense_id": expense.id,
                    "tax_ids": [Command.set(expense.tax_ids.ids)],
                    "tax_tag_ids": base_line_values["tax_tag_ids"],
                    "balance": currency.round(
                        expense.total_amount - total_tax_line_balance
                    ),
                }
            )

            partner = self._get_employee_fallback_partner()
            move_lines.append(
                {
                    "name": line_name,
                    "account_id": self._get_expense_account_destination(),
                    "partner_id": partner.id,
                    "expense_id": expense.id,
                    "balance": -currency.round(expense.total_amount),
                }
            )

        return {
            **self._prepare_move_vals(),
            "journal_id": entry_journal.id,
            "move_type": "entry",
            "ref": entry_ref,
            "line_ids": [Command.create(line) for line in move_lines],
        }

    def _prepare_bills_vals(self):
        self.ensure_one()
        move_vals = super()._prepare_bills_vals()
        invoice_expense = self.expense_line_ids.filtered(
            lambda exp: exp.expense_document_type == "invoice"
        )[:1]

        move_vals["ref"] = (
            invoice_expense.invoice_number or ""
        ).strip() or self._get_invoice_reference()
        move_vals["invoice_date"] = (
            invoice_expense.invoice_date_manual
            or move_vals.get("invoice_date")
            or self.accounting_date
            or fields.Date.context_today(self)
        )

        if invoice_expense.invoice_partner_id:
            move_vals["partner_id"] = invoice_expense.invoice_partner_id.id
            move_vals["commercial_partner_id"] = (
                invoice_expense.invoice_partner_id.commercial_partner_id.id
            )
        elif not move_vals.get("partner_id"):
            partner = self._get_employee_fallback_partner()
            move_vals["partner_id"] = partner.id
            move_vals["commercial_partner_id"] = partner.id

        notes = "\n".join(
            note.strip()
            for note in self.expense_line_ids.mapped("invoice_notes")
            if note and note.strip()
        )
        if notes:
            move_vals["narration"] = notes
        return move_vals

    def _do_create_moves(self):
        self = self.with_context(clean_context(self.env.context))

        invoice_sheets = self.filtered(lambda sheet: sheet._is_invoice_sheet())
        entry_sheets = (self - invoice_sheets).filtered(
            lambda sheet: sheet._is_entry_sheet()
        )
        payment_sheets = self - invoice_sheets - entry_sheets

        for sheet in invoice_sheets:
            sheet.accounting_date = (
                sheet.accounting_date or sheet._calculate_default_accounting_date()
            )

        invoice_moves = (
            self.env["account.move"]
            .sudo()
            .create([sheet._prepare_bills_vals() for sheet in invoice_sheets])
        )
        for move in invoice_moves:
            move._message_set_main_attachment_id(
                move.attachment_ids, force=True, filter_xml=False
            )

        moves = invoice_moves
        if entry_sheets:
            moves |= (
                self.env["account.move"]
                .sudo()
                .create([sheet._prepare_entry_vals() for sheet in entry_sheets])
            )

        if payment_sheets:
            move_vals_list, payment_vals_list = zip(
                *[
                    expense._prepare_payments_vals()
                    for expense in payment_sheets.expense_line_ids
                ]
            )
            payment_moves = self.env["account.move"].sudo().create(move_vals_list)
            for payment_vals, move in zip(payment_vals_list, payment_moves):
                payment_vals["move_id"] = move.id
            payments = self.env["account.payment"].sudo().create(payment_vals_list)
            for payment, move in zip(payments, payment_moves):
                move.update(
                    {
                        "origin_payment_id": payment.id,
                        # We need to put the journal_id because editing origin_payment_id triggers a re-computation chain
                        # that voids the company_currency_id of the lines
                        "journal_id": move.journal_id.id,
                    }
                )
            moves |= payment_moves

        return moves.sudo(self.env.su)

    def action_sheet_move_post(self):
        # The vendor bill of an invoice-type report is posted from Accounting, never from the report itself.
        invoice_sheets = self.filtered(lambda sheet: sheet._is_invoice_sheet())
        return super(HrExpenseSheet, self - invoice_sheets).action_sheet_move_post()
