import base64

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.hr_expense.tests.common import TestExpenseCommon


@tagged("-at_install", "post_install")
class TestHrExpenseDocumentType(TestExpenseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.misc_journal = cls.company_data["default_journal_misc"]
        cls.env["ir.config_parameter"].sudo().set_param(
            "hr.expense.entry_journal_id", cls.misc_journal.id
        )
        # Product without cost, so the amount is typed by the user.
        cls.product_no_cost = cls.env["product.product"].create(
            {
                "name": "General expense",
                "default_code": "EXP_GEN",
                "standard_price": 0.0,
                "can_be_expensed": True,
            }
        )

    def _create_expense(self, document_type="invoice", amount=100.0):
        return self.env["hr.expense"].create(
            {
                "name": f"Expense {document_type}",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount_currency": amount,
                "expense_document_type": document_type,
                "payment_mode": "own_account",
            }
        )

    def _create_invoice_expense(
        self,
        amount=100.0,
        partner=None,
        number=None,
        invoice_date=None,
    ):
        vals = {
            "name": "Invoice Expense",
            "employee_id": self.expense_employee.id,
            "product_id": self.product_no_cost.id,
            "total_amount_currency": amount,
            "expense_document_type": "invoice",
            "payment_mode": "own_account",
        }
        if partner:
            vals["invoice_partner_id"] = partner.id
        if number:
            vals["invoice_number"] = number
        if invoice_date:
            vals["invoice_date_manual"] = invoice_date
        return self.env["hr.expense"].create(vals)

    def _create_sheet(self, name, expense_vals, accounting_date=None):
        vals = {
            "name": name,
            "employee_id": self.expense_employee.id,
            "employee_journal_id": self.company_data["default_journal_purchase"].id,
            "expense_line_ids": [(0, 0, expense_vals)],
        }
        if accounting_date:
            vals["accounting_date"] = accounting_date
        return self.env["hr.expense.sheet"].create(vals)

    def test_default_document_type_from_company(self):
        self.env.company.expense_default_document_type = "invoice"
        expense = self.env["hr.expense"].create(
            {
                "name": "Expense without document type",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount_currency": 100.0,
            }
        )
        self.assertEqual(expense.expense_document_type, "invoice")

    def test_invoice_flow_keeps_bill_in_draft(self):
        expense = self._create_invoice_expense(amount=110.0)
        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Invoice Sheet Draft Bill",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()
        sheet.action_sheet_move_post()

        self.assertEqual(sheet.account_move_ids.move_type, "in_invoice")
        self.assertEqual(sheet.account_move_ids.state, "draft")
        self.assertEqual(sheet.state, "approve")

    def test_split_sheet_values_by_document_type(self):
        expense_invoice = self._create_expense(document_type="invoice", amount=120.0)
        expense_entry = self._create_expense(document_type="entry", amount=80.0)

        values = (expense_invoice + expense_entry)._get_default_expense_sheet_values()
        self.assertEqual(len(values), 2)

        sheet_line_sets = {
            tuple(command[2])
            for vals in values
            for command in vals["expense_line_ids"]
            if command[0] == 6
        }
        self.assertIn((expense_invoice.id,), sheet_line_sets)
        self.assertIn((expense_entry.id,), sheet_line_sets)

    def test_entry_flow_creates_misc_entry(self):
        sheet = self._create_sheet(
            "Entry Sheet",
            {
                "name": "Entry Expense",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount_currency": 150.0,
                "expense_document_type": "entry",
            },
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()
        sheet.action_sheet_move_post()

        move = sheet.account_move_ids
        self.assertEqual(len(move), 1)
        self.assertEqual(sheet.state, "post")
        self.assertEqual(move.move_type, "entry")
        self.assertEqual(move.journal_id, self.misc_journal)
        self.assertTrue(move.ref.startswith("GASTOS "))

        payable_lines = move.line_ids.filtered(
            lambda line: line.account_type == "liability_payable"
        )
        self.assertTrue(payable_lines)
        self.assertTrue(any(line.expense_id for line in payable_lines))

    def test_entry_flow_requires_entry_journal(self):
        self.env["ir.config_parameter"].sudo().set_param(
            "hr.expense.entry_journal_id", False
        )
        sheet = self._create_sheet(
            "Entry Sheet Without Journal",
            {
                "name": "Entry Expense",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount_currency": 150.0,
                "expense_document_type": "entry",
            },
        )
        sheet.action_submit_sheet()
        with self.assertRaises(UserError):
            sheet.action_approve_expense_sheets()

    def test_invoice_attachments_copied_without_duplicates(self):
        sheet = self._create_sheet(
            "Invoice Sheet",
            {
                "name": "Invoice Expense",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount_currency": 90.0,
                "expense_document_type": "invoice",
            },
        )
        expense = sheet.expense_line_ids

        payload = base64.b64encode(b"same-pdf-content")
        for _i in range(2):
            self.env["ir.attachment"].create(
                {
                    "name": "ticket.pdf",
                    "datas": payload,
                    "mimetype": "application/pdf",
                    "res_model": "hr.expense",
                    "res_id": expense.id,
                }
            )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        move = sheet.account_move_ids
        self.assertEqual(move.state, "draft")
        self.assertEqual(
            move.ref,
            f"@gastos {self.expense_employee.name} con factura",
        )
        move_attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "account.move"), ("res_id", "=", move.id)]
        )
        self.assertEqual(len(move_attachments), 1)

    def test_invoice_flow_maps_invoice_fields_to_move(self):
        partner = self.env["res.partner"].create(
            {
                "name": "Proveedor Factura",
                "supplier_rank": 1,
            }
        )
        invoice_date = fields.Date.to_date("2026-03-10")
        expense = self._create_invoice_expense(
            amount=140.0,
            partner=partner,
            number="FAC-2026-001",
            invoice_date=invoice_date,
        )

        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Invoice Sheet Mapped",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        move = sheet.account_move_ids
        self.assertEqual(move.move_type, "in_invoice")
        self.assertEqual(move.partner_id, partner)
        self.assertEqual(move.commercial_partner_id, partner.commercial_partner_id)
        self.assertEqual(move.ref, "FAC-2026-001")
        self.assertEqual(move.invoice_date, invoice_date)

    def test_invoice_flow_uses_sheet_accounting_date(self):
        accounting_date = fields.Date.to_date("2026-03-12")
        sheet = self._create_sheet(
            "Invoice Sheet Accounting Date",
            {
                "name": "Invoice Expense",
                "employee_id": self.expense_employee.id,
                "product_id": self.product_no_cost.id,
                "total_amount_currency": 140.0,
                "expense_document_type": "invoice",
            },
            accounting_date=accounting_date,
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        self.assertEqual(sheet.account_move_ids.invoice_date, accounting_date)

    def test_invoice_flow_without_extra_data_keeps_legacy_behavior(self):
        expense = self._create_invoice_expense(amount=110.0)
        sheet = self.env["hr.expense.sheet"].create(
            {
                "name": "Invoice Sheet Legacy",
                "employee_id": self.expense_employee.id,
                "employee_journal_id": self.company_data["default_journal_purchase"].id,
                "expense_line_ids": [(6, 0, [expense.id])],
            }
        )

        sheet.action_submit_sheet()
        sheet.action_approve_expense_sheets()

        self.assertEqual(
            sheet.account_move_ids.ref,
            f"@gastos {self.expense_employee.name} con factura",
        )

    def test_split_sheet_values_by_invoice_partner_and_number(self):
        partner_a = self.env["res.partner"].create({"name": "Proveedor A", "supplier_rank": 1})
        partner_b = self.env["res.partner"].create({"name": "Proveedor B", "supplier_rank": 1})
        expense_1 = self._create_invoice_expense(partner=partner_a, number="F-001", amount=50.0)
        expense_2 = self._create_invoice_expense(partner=partner_a, number="F-001", amount=60.0)
        expense_3 = self._create_invoice_expense(partner=partner_a, number="F-002", amount=70.0)
        expense_4 = self._create_invoice_expense(partner=partner_b, number="F-001", amount=80.0)

        values = (expense_1 + expense_2 + expense_3 + expense_4)._get_default_expense_sheet_values()

        self.assertEqual(len(values), 3)
        line_groups = sorted(
            sorted(command[2])
            for vals in values
            for command in vals["expense_line_ids"]
            if command[0] == 6
        )
        self.assertEqual(
            line_groups,
            sorted(
                [
                    sorted([expense_1.id, expense_2.id]),
                    [expense_3.id],
                    [expense_4.id],
                ]
            ),
        )
