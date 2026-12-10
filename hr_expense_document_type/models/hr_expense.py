from odoo import _, Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_round
from odoo.tools.misc import clean_context


ENTRY_JOURNAL_PARAM = "hr.expense.entry_journal_id"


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
    invoice_number = fields.Char(string="Nº factura", tracking=True)
    invoice_date_manual = fields.Date(string="Fecha factura", tracking=True)
    invoice_notes = fields.Text(string="Observaciones factura", tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("expense_document_type"):
                continue
            company = (
                self.env["res.company"].browse(vals["company_id"])
                if vals.get("company_id")
                else self.env.company
            )
            vals["expense_document_type"] = (
                company.sudo().expense_default_document_type or "entry"
            )
        return super().create(vals_list)

    def _get_default_expense_sheet_values(self):
        # If there is an expense with total_amount == 0, it means that expense has
        # not been processed by OCR yet
        expenses_with_amount = self.filtered(
            lambda expense: not (
                expense.currency_id.is_zero(expense.total_amount_currency)
                or expense.company_currency_id.is_zero(expense.total_amount)
                or (
                    expense.product_id
                    and not float_round(
                        expense.quantity,
                        precision_rounding=expense.product_uom_id.rounding,
                    )
                )
            )
        )

        if any(expense.state != "draft" or expense.sheet_id for expense in expenses_with_amount):
            raise UserError(_("You cannot report twice the same line!"))
        if not expenses_with_amount:
            raise UserError(_("You cannot report the expenses without amount!"))
        if len(self.company_id) != 1:
            raise UserError(_("You cannot report expenses for different companies in the same report."))
        if len(expenses_with_amount.mapped("employee_id")) != 1:
            raise UserError(_("You cannot report expenses for different employees in the same report."))
        if any(not expense.product_id for expense in expenses_with_amount):
            raise UserError(_("You can not create report without category."))

        grouped_expenses = {}
        for expense in expenses_with_amount:
            doc_type_key = (
                expense.expense_document_type
                if expense.payment_mode == "own_account"
                else "invoice"
            )
            if expense.payment_mode == "own_account" and doc_type_key == "invoice":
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
            doc_label = dict(self._fields["expense_document_type"].selection).get(doc_type, doc_type)

            sheet_name = self.env["hr.expense.sheet"]._get_default_sheet_name(todo)
            if not sheet_name and len(grouped_expenses) > 1:
                sheet_name = _(
                    "New Expense Report, paid by %(paid_by)s (%(doc_type)s)",
                    paid_by=paid_by,
                    doc_type=doc_label,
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

    def _get_expense_account_destination(self):
        self.ensure_one()
        if self.payment_mode == "company_account":
            return self.sheet_id._get_expense_account_destination()

        employee = self.employee_id.sudo()
        partner = (
            employee.work_contact_id.commercial_partner_id
            or employee.user_partner_id.commercial_partner_id
            or employee.user_id.partner_id.commercial_partner_id
            or self.company_id.partner_id.commercial_partner_id
        ).with_company(self.company_id)
        account_dest = partner.property_account_payable_id or partner.parent_id.property_account_payable_id
        if not account_dest:
            raise UserError(
                _(
                    "No payable account found for employee '%(employee)s' or fallback partner '%(partner)s'.",
                    employee=self.employee_id.name,
                    partner=partner.display_name,
                )
            )
        return account_dest.id


class HrExpenseSheet(models.Model):
    _inherit = "hr.expense.sheet"

    def _get_entry_journal(self):
        self.ensure_one()
        journal_id = self.env["ir.config_parameter"].sudo().get_param(ENTRY_JOURNAL_PARAM)
        if not journal_id:
            return self.env["account.journal"]
        return self.env["account.journal"].browse(int(journal_id)).exists()

    def _is_entry_sheet(self):
        self.ensure_one()
        if self.payment_mode != "own_account":
            return False
        types = self.expense_line_ids.mapped("expense_document_type")
        return len(types) == 1 and types[0] == "entry"

    @api.constrains("expense_line_ids")
    def _check_expense_document_type(self):
        for sheet in self.filtered(lambda s: s.payment_mode == "own_account"):
            if len(sheet.expense_line_ids.mapped("expense_document_type")) > 1:
                raise ValidationError(_("Expenses in the same report must have the same document type."))

    def _get_entry_reference(self):
        self.ensure_one()
        date_value = (
            max(self.expense_line_ids.mapped("date"))
            or fields.Date.context_today(self)
        )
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
            or employee.user_id.partner_id.commercial_partner_id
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
            raise UserError(_("Expense Entry Journal company must match the expense report company."))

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
            )
            base_lines = [base_line]
            account_tax._add_tax_details_in_base_lines(base_lines, self.company_id)
            account_tax._round_base_lines_tax_details(base_lines, self.company_id)
            account_tax._add_accounting_data_in_base_lines_tax_details(
                base_lines, self.company_id
            )
            tax_results = account_tax._prepare_tax_lines(base_lines, self.company_id)

            for base_line, to_update in tax_results["base_lines_to_update"]:
                move_lines.append(
                    {
                        "name": line_name,
                        "account_id": base_line["account_id"].id,
                        "product_id": base_line["product_id"].id,
                        "analytic_distribution": base_line["analytic_distribution"],
                        "expense_id": expense.id,
                        "tax_ids": [Command.set(expense.tax_ids.ids)],
                        "tax_tag_ids": to_update["tax_tag_ids"],
                        "balance": to_update["balance"],
                        "amount_currency": to_update["amount_currency"],
                        "currency_id": currency.id,
                    }
                )

            for tax_line in tax_results["tax_lines_to_add"]:
                move_lines.append(
                    {
                        **tax_line,
                        "name": f"{entry_ref}: {tax_line['name']}",
                        "expense_id": expense.id,
                    }
                )

            partner = self._get_employee_fallback_partner()
            move_lines.append(
                {
                    "name": line_name,
                    "account_id": expense._get_expense_account_destination(),
                    "partner_id": partner.id,
                    "expense_id": expense.id,
                    "balance": -currency.round(expense.total_amount),
                    "amount_currency": -currency.round(expense.total_amount),
                    "currency_id": currency.id,
                }
            )

        move_vals = self._prepare_move_vals()
        # An entry is not an invoice: keep the accounting date and drop the
        # invoice date coming from `_prepare_move_vals`.
        move_vals.pop("invoice_date", None)
        move_vals.update(
            {
                "date": self.accounting_date or fields.Date.context_today(self),
                "journal_id": entry_journal.id,
                "move_type": "entry",
                "ref": entry_ref,
                "line_ids": [Command.create(line) for line in move_lines],
            }
        )
        return move_vals

    def _prepare_bills_vals(self):
        self.ensure_one()
        move_vals = super()._prepare_bills_vals()
        invoice_expenses = self.expense_line_ids.filtered(
            lambda exp: exp.expense_document_type == "invoice"
        )
        invoice_expense = invoice_expenses[:1]

        move_vals["ref"] = (
            (invoice_expense.invoice_number or "").strip()
            or self._get_invoice_reference()
        )
        if invoice_expense.invoice_date_manual:
            move_vals["invoice_date"] = invoice_expense.invoice_date_manual

        if invoice_expense.invoice_partner_id:
            move_vals["partner_id"] = invoice_expense.invoice_partner_id.id
            move_vals["commercial_partner_id"] = invoice_expense.invoice_partner_id.commercial_partner_id.id
        elif not move_vals.get("partner_id"):
            partner = self._get_employee_fallback_partner()
            move_vals["partner_id"] = partner.id
            move_vals["commercial_partner_id"] = partner.id

        # Copy the attachments of the invoice expenses, without duplicating the
        # ones having the same checksum, name and mimetype.
        attachment_commands = []
        attachment_keys = set()
        for attachment in invoice_expenses.attachment_ids:
            key = (
                attachment.checksum or False,
                attachment.name or False,
                attachment.mimetype or False,
            )
            if key in attachment_keys:
                continue
            attachment_keys.add(key)
            attachment_commands.append(
                Command.create(
                    attachment.copy_data(
                        {
                            "res_model": "account.move",
                            "res_id": False,
                            "raw": attachment.raw,
                        }
                    )[0]
                )
            )
        move_vals["attachment_ids"] = attachment_commands
        return move_vals

    def _do_create_moves(self):
        """Create a miscellaneous entry for the 'Gasto' reports instead of a bill.

        The reports of type 'Gasto' (paid by the employee) do not generate a
        vendor bill but a journal entry in the configured miscellaneous journal.
        Everything else ('Factura' reports and company paid expenses) is handled
        by the core implementation.
        """
        self = self.with_context(clean_context(self.env.context))
        entry_sheets = self.filtered(lambda sheet: sheet._is_entry_sheet())
        moves = super(HrExpenseSheet, self - entry_sheets)._do_create_moves()
        if not entry_sheets:
            return moves

        for sheet in entry_sheets:
            sheet.accounting_date = (
                sheet.accounting_date or sheet._calculate_default_accounting_date()
            )
        return moves | self.env["account.move"].sudo().create(
            [sheet._prepare_entry_vals() for sheet in entry_sheets]
        )

    def action_sheet_move_post(self):
        """Post the journal entries but leave the vendor bills in draft.

        The bills created from 'Factura' expenses are reviewed and posted by the
        accounting team, as they were in 16.0.
        """
        self.filtered(lambda sheet: not sheet.account_move_ids)._do_create_moves()

        company_sheets = self.filtered(lambda sheet: sheet.payment_mode == "company_account")
        employee_sheets = self - company_sheets

        employee_sheets.account_move_ids.filtered(
            lambda move: move.move_type != "in_invoice"
        ).action_post()
        company_sheets.account_move_ids.origin_payment_id.action_post()
