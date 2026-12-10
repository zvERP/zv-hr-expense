import base64

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.hr_expense.tests.common import TestExpenseCommon


@tagged("-at_install", "post_install")
class TestHrExpenseVendorBill(TestExpenseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.misc_journal = cls.company_data["default_journal_misc"]
        cls.env["ir.config_parameter"].sudo().set_param(
            "hr_expense.entry_journal_id", cls.misc_journal.id
        )
        cls.product_no_cost = cls.env["product.product"].create(
            {
                "name": "Expense with no cost",
                "can_be_expensed": True,
                "standard_price": 0.0,
                "supplier_taxes_id": [Command.clear()],
                "property_account_expense_id": cls.copy_account(
                    cls.company_data["default_account_expense"]
                ).id,
            }
        )

    def _create_invoice_expense(
        self, amount=100.0, payment_mode="own_account", partner=None, number=None
    ):
        vals = {
            "name": "Invoice Expense",
            "employee_id": self.expense_employee.id,
            "product_id": self.product_no_cost.id,
            "total_amount": amount,
            "expense_document_type": "invoice",
            "payment_mode": payment_mode,
        }
        if partner:
            vals["invoice_partner_id"] = partner.id
        if number:
            vals["invoice_number"] = number
        return self.env["hr.expense"].create(vals)

    def _create_entry_sheet(self, name, amount=150.0, product=None, **line_values):
        return self.env["hr.expense.sheet"].create(
            {
                "name": name,
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [
                    (
                        0,
                        0,
                        {
                            "name": "Entry Expense",
                            "employee_id": self.expense_employee.id,
                            "product_id": (product or self.product_no_cost).id,
                            "total_amount": amount,
                            "expense_document_type": "entry",
                            **line_values,
                        },
                    )
                ],
            }
        )

    def test_invoice_own_account_creates_draft_vendor_bill_with_attachment(self):
        partner = self.env["res.partner"].create(
            {"name": "Proveedor OA", "supplier_rank": 1}
        )
        expense = self._create_invoice_expense(partner=partner, number="OA-001")
        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Invoice Own Account",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        payload = base64.b64encode(b"invoice-content")
        self.env["ir.attachment"].create(
            {
                "name": "invoice.pdf",
                "datas": payload,
                "mimetype": "application/pdf",
                "res_model": "hr.expense",
                "res_id": expense.id,
            }
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        move = sheet.account_move_ids
        self.assertEqual(len(move), 1)
        self.assertEqual(move.move_type, "in_invoice")
        self.assertEqual(move.state, "draft")
        self.assertEqual(move.partner_id, partner)
        self.assertEqual(move.ref, "OA-001")
        self.assertEqual(sheet.state, "approve")

        move_attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(move_attachments), 1)
        self.assertEqual(
            move.message_main_attachment_id,
            move_attachments,
            "The copied attachment must be set as main attachment so 'Print Original Bills' can find it.",
        )

        # The bill is posted from Accounting. The report then follows the bill state.
        move.action_post()
        self.assertEqual(sheet.state, "post")

    def test_invoice_company_account_creates_draft_vendor_bill_without_payment(self):
        partner = self.env["res.partner"].create(
            {"name": "Proveedor CA", "supplier_rank": 1}
        )
        expense = self._create_invoice_expense(
            amount=180.0,
            payment_mode="company_account",
            partner=partner,
            number="CA-001",
        )
        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Invoice Company Account",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        self.assertTrue(sheet.use_invoice_journal)
        self.assertEqual(
            sheet.journal_id, self.company_data["default_journal_purchase"]
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        move = sheet.account_move_ids
        self.assertEqual(len(move), 1)
        self.assertEqual(move.move_type, "in_invoice")
        self.assertEqual(move.state, "draft")
        self.assertEqual(move.ref, "CA-001")
        self.assertEqual(move.journal_id, self.company_data["default_journal_purchase"])
        self.assertTrue(
            move.invoice_date, "The bill must get a bill date so it can be posted."
        )

        payments = self.env["account.payment"].search(
            [("expense_sheet_id", "=", sheet.id)]
        )
        self.assertFalse(payments)

    def test_invoice_requires_supplier_and_number_before_submit(self):
        expense = self._create_invoice_expense(amount=90.0)

        with self.assertRaises(UserError):
            expense.action_submit_expenses()

        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Missing Invoice Data",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )
        with self.assertRaises(UserError):
            sheet.action_submit_sheet()

    def test_entry_flow_creates_misc_entry(self):
        sheet = self._create_entry_sheet("Entry Sheet")

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        move = sheet.account_move_ids
        self.assertEqual(len(move), 1)
        self.assertEqual(move.move_type, "entry")
        self.assertEqual(move.journal_id, self.misc_journal)
        self.assertEqual(move.state, "draft")

        sheet.action_sheet_move_post()

        self.assertEqual(move.state, "posted")
        self.assertEqual(sheet.state, "post")

    def test_entry_flow_with_taxes_creates_balanced_misc_entry(self):
        taxed_product = self.env["product.product"].create(
            {
                "name": "Expense with tax",
                "can_be_expensed": True,
                "standard_price": 0.0,
                "supplier_taxes_id": [Command.set(self.tax_purchase_a.ids)],
                "property_account_expense_id": self.copy_account(
                    self.company_data["default_account_expense"]
                ).id,
            }
        )
        sheet = self._create_entry_sheet(
            "Entry Sheet Taxed", amount=115.0, product=taxed_product
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        move = sheet.account_move_ids
        self.assertEqual(move.move_type, "entry")
        self.assertEqual(move.journal_id, self.misc_journal)
        self.assertAlmostEqual(sum(move.line_ids.mapped("balance")), 0.0, places=2)
        tax_lines = move.line_ids.filtered("tax_repartition_line_id")
        self.assertEqual(len(tax_lines), 1)
        self.assertAlmostEqual(tax_lines.balance, 15.0, places=2)

    def test_entry_flow_company_account_creates_payment(self):
        sheet = self._create_entry_sheet(
            "Entry Sheet Company",
            amount=120.0,
            payment_mode="company_account",
        )
        sheet.payment_method_line_id = self.outbound_payment_method_line

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        payment = self.env["account.payment"].search(
            [("expense_sheet_id", "=", sheet.id)]
        )
        self.assertEqual(len(payment), 1)
        self.assertEqual(payment.move_id.state, "draft")
        self.assertEqual(sheet.state, "approve")

        sheet.action_sheet_move_post()

        self.assertEqual(payment.move_id.state, "posted")
        self.assertEqual(sheet.state, "done")
        self.assertEqual(sheet.payment_state, "paid")
        self.assertFalse(
            sheet.account_move_ids.filtered(
                lambda move: move.journal_id == self.misc_journal
            )
        )

    def test_submit_groups_expenses_by_document_type_and_supplier(self):
        partner_a = self.env["res.partner"].create(
            {"name": "Proveedor A", "supplier_rank": 1}
        )
        partner_b = self.env["res.partner"].create(
            {"name": "Proveedor B", "supplier_rank": 1}
        )
        expense_a = self._create_invoice_expense(partner=partner_a, number="A-001")
        expense_b = self._create_invoice_expense(partner=partner_b, number="B-001")
        expense_entry = self.env["hr.expense"].create(
            {
                "name": "Entry Expense",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount": 50.0,
                "expense_document_type": "entry",
            }
        )

        action = (expense_a | expense_b | expense_entry).action_submit_expenses()
        sheets = self.env["hr.expense.sheet"].search(action["domain"])

        self.assertEqual(len(sheets), 3)
        self.assertEqual(
            len(sheets.filtered(lambda sheet: sheet._is_invoice_sheet())), 2
        )
        self.assertEqual(len(sheets.filtered(lambda sheet: sheet._is_entry_sheet())), 1)
        self.assertEqual(sheets.expense_line_ids, expense_a | expense_b | expense_entry)

    def test_entry_payment_state_reflects_reconciliation(self):
        sheet = self._create_entry_sheet("Entry Sheet Payment")

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()
        sheet.action_sheet_move_post()

        move = sheet.account_move_ids
        self.assertEqual(move.payment_state, "not_paid")
        self.assertEqual(sheet.payment_state, "not_paid")

        payment_register = (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=move.ids)
            .create({})
        )
        payment_register._create_payments()

        self.assertEqual(move.payment_state, "paid")
        self.assertEqual(sheet.payment_state, "paid")

        with self.assertRaises(UserError):
            self.env["account.payment.register"].with_context(
                active_model="account.move", active_ids=move.ids
            ).create({})

    def test_entry_journal_setting_is_used_by_entry_sheets(self):
        other_journal = self.env["account.journal"].create(
            {
                "name": "Miscellaneous 2",
                "code": "MSC2",
                "type": "general",
                "company_id": self.company_data["company"].id,
            }
        )
        settings = self.env["res.config.settings"].create(
            {"expense_entry_journal_id": other_journal.id}
        )
        settings.execute()
        self.env["res.config.settings"].get_views([(False, "form")])

        sheet = self._create_entry_sheet("Entry Sheet Other Journal")
        self.assertEqual(sheet._get_entry_journal(), other_journal)

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()
        sheet.action_sheet_move_post()

        self.assertEqual(sheet.account_move_ids.journal_id, other_journal)
        self.assertEqual(sheet.state, "post")

    def test_expense_form_shows_invoice_fields_for_invoice_type(self):
        partner = self.env["res.partner"].create(
            {"name": "Proveedor Form", "supplier_rank": 1}
        )
        expense = self.env["hr.expense"].create(
            {
                "name": "Form Expense",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount": 70.0,
            }
        )

        with Form(expense) as form:
            form.expense_document_type = "invoice"
            form.invoice_partner_id = partner
            form.invoice_number = "F-001"
            form.invoice_notes = "Nota de la factura"

        self.assertEqual(expense.expense_document_type, "invoice")
        self.assertEqual(expense.invoice_partner_id, partner)
        self.assertEqual(expense.invoice_number, "F-001")

        # The invoice fields are hidden for entry-type expenses.
        with Form(expense) as form:
            form.expense_document_type = "entry"
            with self.assertRaises(AssertionError):
                form.invoice_number = "F-002"

    def test_sheet_form_shows_expense_journal_for_invoice_reports(self):
        partner = self.env["res.partner"].create(
            {"name": "Proveedor Form CA", "supplier_rank": 1}
        )
        expense = self._create_invoice_expense(
            payment_mode="company_account", partner=partner, number="CA-002"
        )
        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Invoice Form Sheet",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        with Form(sheet) as form:
            form.employee_journal_id = self.company_data["default_journal_purchase"]
            with self.assertRaises(AssertionError):
                form.payment_method_line_id = self.outbound_payment_method_line

    def test_standard_approval_flow_is_kept(self):
        partner = self.env["res.partner"].create(
            {"name": "Proveedor Approvals", "supplier_rank": 1}
        )
        expense = self._create_invoice_expense(partner=partner, number="AP-001")
        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Approval Flow",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        sheet.action_submit_sheet()
        self.assertEqual(sheet.state, "submit")
