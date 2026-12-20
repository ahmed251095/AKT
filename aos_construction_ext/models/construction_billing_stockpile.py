# -*- coding: utf-8 -*-
"""Materials delivered to site and not yet built in.

A contractor who has brought steel onto the site has spent the money on
it, and the contract pays a share of that before the steel becomes part
of anything measurable. The trade calls it stockpiling, and it is
argued on the certificate beside the measured work rather than inside
it: the items are not bill items, they are not measured against a
contract quantity, and the share released on them is its own figure.

So they are their own lines on their own tab, with the same four
columns the sheet uses everywhere else -- what it is, how much of it,
at what rate, and what share of that is released.
"""
from odoo import api, fields, models

from .approval_lock import refuse, typed_fields

CONFIRMED_STATES = ('approved', 'invoiced', 'paid')


class ConstructionRABillingStockpile(models.Model):
    _name = 'construction.ra.billing.stockpile'
    _description = 'Certificate Stockpiled Materials'
    _order = 'sequence, id'

    billing_id = fields.Many2one(
        'construction.ra.billing', string='Certificate',
        required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    currency_id = fields.Many2one(
        related='billing_id.currency_id', store=True)

    name = fields.Char(
        string='Item', required=True,
        help='The material delivered to site.')
    product_id = fields.Many2one(
        'product.product', string='Product',
        help='Optional. The catalogue product, where the material is one.')
    uom_id = fields.Many2one('uom.uom', string='Unit')
    qty = fields.Float(string='Quantity', digits=(12, 3))
    unit_rate = fields.Monetary(
        string='Unit Rate', currency_field='currency_id')

    amount = fields.Monetary(
        string='Amount', compute='_compute_amount', store=True,
        currency_field='currency_id', help='Quantity × Unit Rate')

    @api.depends('qty', 'unit_rate')
    def _compute_amount(self):
        for line in self:
            line.amount = line.qty * line.unit_rate

    #: Stockpiled material is rarely released in full -- the contract
    #: holds a share back until it is built in -- so the share is typed
    #: per line the way it is on a certificate item. A hundred is all of
    #: it, which is what a line is worth until someone says otherwise.
    disbursement_percent = fields.Float(
        string='Disbursement %', default=100.0,
        help='How much of this item\'s amount is paid out. 100 is all of '
             'it; 80 on an amount of 100 disburses 80.')
    disbursement_amount = fields.Monetary(
        string='Disbursement Amount', compute='_compute_disbursement_amount',
        store=True, currency_field='currency_id',
        help='Amount × Disbursement %')

    @api.depends('amount', 'disbursement_percent')
    def _compute_disbursement_amount(self):
        for line in self:
            line.disbursement_amount = (
                line.amount * line.disbursement_percent / 100.0)

    @api.onchange('product_id')
    def _onchange_product(self):
        if self.product_id:
            self.name = self.product_id.display_name
            self.uom_id = self.product_id.uom_id

    # ------------------------------------------------------------------
    # Frozen with the certificate it is on
    # ------------------------------------------------------------------
    # The same rule the certificate's own lines follow: once a
    # certificate is approved its figures are what somebody signed, and
    # the stockpile is one of those figures.
    def _approved_certificate_message(self):
        return self.env._(
            'This certificate is approved, so its stockpiled materials '
            'cannot be changed. Reset it to draft first.')

    def write(self, vals):
        if typed_fields(self, vals):
            frozen = self.filtered(
                lambda line: line.billing_id.state in CONFIRMED_STATES)
            if frozen:
                refuse(frozen.billing_id, self._approved_certificate_message())
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        billings = self.env['construction.ra.billing'].browse([
            vals['billing_id'] for vals in vals_list if vals.get('billing_id')])
        frozen = billings.filtered(
            lambda billing: billing.state in CONFIRMED_STATES)
        if frozen:
            refuse(frozen, self._approved_certificate_message())
        return super().create(vals_list)

    def unlink(self):
        frozen = self.billing_id.filtered(
            lambda billing: billing.state in CONFIRMED_STATES)
        if frozen:
            refuse(frozen, self._approved_certificate_message())
        return super().unlink()
