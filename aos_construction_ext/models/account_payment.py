from odoo import api, fields, models

#: A payment counts as settled once it has left the draft stage.
SETTLED_STATES = ('in_process', 'paid')


class AccountPayment(models.Model):
    _inherit = 'account.payment'

    construction_custody_id = fields.Many2one(
        'construction.custody', string='Cash Custody', index=True, copy=False,
        help='The custody this payment handed cash to.')

    construction_tender_id = fields.Many2one(
        'construction.tender', string='Tender Document Fee For', index=True,
        copy=False,
        help='The tender whose conditions booklet this payment pays for. '
             'Settling the payment marks the booklet as purchased.')

    @api.model_create_multi
    def create(self, vals_list):
        payments = super().create(vals_list)
        payments._sync_tender_booklet()
        return payments

    def write(self, vals):
        result = super().write(vals)
        if {'state', 'date', 'construction_tender_id'} & vals.keys():
            self._sync_tender_booklet()
        return result

    def _sync_tender_booklet(self):
        """Keep the tender's booklet status in step with its fee payment.

        The office should not have to tick a box that the accounting entry
        already answers: once the fee is actually paid the booklet is bought,
        and if the payment is pulled back to draft it is not.
        """
        for payment in self:
            tender = payment.construction_tender_id
            if not tender:
                continue
            if payment.state in SETTLED_STATES:
                if (tender.tender_doc_payment_id == payment
                        and tender.tender_doc_purchased
                        and tender.tender_doc_purchase_date == payment.date):
                    # Already in step. Writing again would bounce back here
                    # through the tender's own mirror and never settle.
                    continue
                tender.write({
                    'tender_doc_payment_id': payment.id,
                    'tender_doc_purchased': True,
                    'tender_doc_purchase_date': payment.date,
                })
                tender.message_post(body=tender.env._(
                    'Conditions booklet fee settled by %s.',
                    payment.display_name))
            elif tender.tender_doc_payment_id == payment \
                    and tender.tender_doc_purchased:
                tender.write({
                    'tender_doc_purchased': False,
                    'tender_doc_purchase_date': False,
                })


class AccountMove(models.Model):
    _inherit = 'account.move'

    construction_custody_id = fields.Many2one(
        'construction.custody', string='Cash Custody', index=True, copy=False,
        help='The custody this entry was raised for.')
    # Copied on purpose, unlike the custody link: a reversal is made by
    # copying the entry, and the reversal belongs on the expense too.
    construction_expense_id = fields.Many2one(
        'construction.expense', string='Construction Expense', index=True,
        help='The expense this entry was raised for.')

    def write(self, vals):
        res = super().write(vals)
        if 'date' in vals:
            self._sync_construction_date()
        return res

    def _sync_construction_date(self):
        """Carry a corrected entry date back to what the entry books.

        An entry is sent back to draft precisely to fix a date someone got
        wrong, and until now the expense and the custody receipt behind it
        kept the old one: three screens showing three dates, with the
        project's spend landing in the wrong month on two of them.

        Only a draft entry carries its date back. Once it is posted the
        date belongs to the books, and a correction there goes through the
        reversal, not through a quiet edit of what the entry pays for.
        """
        # The guards on both models refuse edits to a booked cost, which is
        # what they are for. This is the entry itself writing down the date
        # it ended up with, so it says so.
        Line = self.env['construction.custody.line'].with_context(
            construction_syncing_date=True)
        for move in self.filtered(lambda m: m.state == 'draft' and m.date):
            receipts = Line.search([('settlement_move_id', '=', move.id)])
            expenses = (move.construction_expense_id | receipts.expense_id) \
                .with_context(construction_syncing_date=True)
            if receipts:
                receipts.write({'date': move.date})
            if expenses:
                expenses.write({'date': move.date})
