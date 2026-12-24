# -*- coding: utf-8 -*-
from datetime import date

from odoo import api, fields, models, Command
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, float_round

from .approval_lock import refuse, typed_fields

CONFIRMED_STATES = ('approved', 'invoiced', 'paid')


class ConstructionRABilling(models.Model):
    _inherit = 'construction.ra.billing'

    # ------------------------------------------------------------------
    # Certificate numbering
    # ------------------------------------------------------------------
    # The base declares a certificate number and never fills it, so every
    # certificate reads "0". Contracts are argued certificate by certificate,
    # so each series -- one per subcontract, one per project for the client --
    # gets its own consecutive numbering.
    #: Typed, with the next number in the series offered.
    #:
    #: The base made it read-only and the module filled it on create,
    #: which is right until it isn't: a certificate entered out of
    #: order, a number agreed with the client that skips one, a series
    #: that started before the system did. The surveyor knows the number
    #: the contract calls this certificate; the count below is a
    #: suggestion for the ordinary case, not a rule.
    #:
    #: Still filled automatically when it is left empty, so nobody has
    #: to type a number that was never in question.
    ra_number = fields.Integer(readonly=False)

    def _certificate_series_domain(self):
        self.ensure_one()
        domain = [
            ('project_id', '=', self.project_id.id),
            ('billing_type', '=', self.billing_type),
            ('id', '!=', self.id),
        ]
        if self.billing_type == 'subcontractor':
            domain.append(('subcontract_id', '=', self.subcontract_id.id))
        return domain

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records:
            if not record.ra_number:
                previous = self.search(
                    record._certificate_series_domain(), order='ra_number desc',
                    limit=1)
                record.ra_number = (previous.ra_number or 0) + 1
        # A certificate normally starts as a draft and counts for nobody,
        # but one imported or duplicated straight into an approved state
        # lands in the middle of a series that has already been counted.
        confirmed = records.filtered(lambda c: c.state in CONFIRMED_STATES)
        if confirmed:
            self._sync_cumulative_totals(
                confirmed._cumulative_peers() - confirmed)
        return records

    # ------------------------------------------------------------------
    # A certificate is allowed to come out negative
    # ------------------------------------------------------------------
    #: The base refused a negative net payable. It cannot refuse it any
    #: more, because the figure it guards is no longer what it guarded.
    #:
    #: The net payable used to be this period's measured work less the
    #: deductions, and that going negative really did mean something was
    #: wrong -- a deduction larger than the work it was struck against.
    #: It is the disbursement less the deductions now: everything
    #: released on the contract to date, less everything the earlier
    #: certificates claimed. That figure is negative whenever a period
    #: claims back more than it adds, which is a real thing for a
    #: certificate to say -- a quantity corrected downwards, a share
    #: lowered on work already paid at full, an item taken off the bill
    #: after it was certified. Refusing it does not prevent the
    #: correction; it only prevents the certificate from stating it.
    #:
    #: The period check the base made in the same method is kept, so the
    #: override carries the decorator rather than dropping it: Odoo
    #: collects constraints by looking for the `_constrains` attribute,
    #: so an override without it would take the whole check off the list
    #: including the dates. `net_payable` is off the trigger list, so the
    #: check no longer even runs when the figure moves.
    @api.constrains('billing_period_start', 'billing_period_end')
    def _check_certificate(self):
        for certificate in self:
            start = certificate.billing_period_start
            end = certificate.billing_period_end
            if start and end and end < start:
                raise ValidationError(self.env._(
                    'Billing period end cannot be earlier than start.'))

    # ------------------------------------------------------------------
    # Stockpiled materials
    # ------------------------------------------------------------------
    #: The two sheets, over the one table of lines.
    #:
    #: `line_ids` is the base's own field, narrowed to the work: every
    #: figure the base reads off it -- the total, the invoice, what the
    #: series carries forward -- is about measured work, and material
    #: standing on site has no business in any of them. The narrowing is
    #: a domain rather than a new field so none of that has to be found
    #: and changed.
    #:
    #: Odoo keeps the domain on both sides: a line added through either
    #: field is created with that field's `kind`, so the two sheets
    #: cannot leak into one another.
    line_ids = fields.One2many(domain=[('kind', '=', 'work')])
    stockpile_ids = fields.One2many(
        'construction.ra.billing.line', 'billing_id',
        string='Stockpiled Materials', copy=True,
        domain=[('kind', '=', 'stockpile')])

    stockpile_total = fields.Monetary(
        string='Stockpile Total', compute='_compute_stockpile_total',
        store=True, currency_field='currency_id',
        help='Σ Disbursement Due (stockpiled materials)')

    @api.depends('stockpile_ids.disbursement_due')
    def _compute_stockpile_total(self):
        for certificate in self:
            certificate.stockpile_total = sum(
                certificate.stockpile_ids.filtered(
                    lambda line: not line.display_type
                ).mapped('disbursement_due'))

    # ------------------------------------------------------------------
    # What is actually payable
    # ------------------------------------------------------------------
    #: The net payable is struck against the disbursement, not against
    #: the total.
    #:
    #: The total is this period's quantities at their rates -- what the
    #: surveyor measured on site. The disbursement is what the contract
    #: owes for it, read off the cumulative series: everything released
    #: to date less everything the earlier certificates claimed. It is
    #: the second that is paid, and it is the second the invoice is drawn
    #: for, so it is the second the deductions come off.
    #:
    #: Only the net payable moves. The total stays what was measured and
    #: the retention stays struck against it, which is what the contract
    #: says to withhold; where the two bases differ the certificate shows
    #: both figures and the difference is argued on the sheet.
    #:
    #: The full `depends` is restated and not only what this adds: Odoo
    #: reads the dependencies off the last definition of the method, so
    #: anything left out here stops triggering the recompute at all.
    @api.depends('line_ids.amount', 'stockpile_total', 'disbursement_total',
                 'previous_billed', 'retention_percent', 'advance_recovery',
                 'other_deductions')
    def _compute_amounts(self):
        super()._compute_amounts()
        for certificate in self:
            # The base totals the work. Material standing on site is owed
            # for too, so what it releases is added on, and the two
            # figures struck against the total follow it up: the net is
            # the total, and the retention is withheld against the whole
            # of what the certificate is worth.
            certificate.total_amount += certificate.stockpile_total
            certificate.net_amount = certificate.total_amount
            # Withheld against the work, not against the material. A
            # retention is held until the works are handed over and
            # released when they stand up; material sitting on site has
            # not been built into anything, so there is nothing about it
            # to guarantee. It is paid at the share agreed on its own
            # line and that is the whole of what is withheld from it.
            certificate.retention_amount = (
                (certificate.net_amount - certificate.stockpile_total)
                * certificate.retention_percent / 100.0)
            # The step between what the contract had released by the
            # certificate before this one and what it has released by
            # this one. Read as a difference of two running figures
            # rather than built up from the period, so the retention is
            # already inside both and is not struck again here.
            #
            # Worked on the work alone, with this certificate's
            # material added at the end. Nothing here reads another
            # certificate's deliveries: the running figures carry the
            # material of whichever certificate they sit on, so any
            # subtraction between two of them drags last period's
            # material into this one's figure and has to be corrected
            # back out. Taking the work on its own needs no correction
            # at all.
            #
            # A line's cumulative disbursement already holds everything
            # measured on the item since the series began, so the
            # difference between the two certificates' is exactly the
            # work of this period.
            previous = certificate._previous_certificate()
            work = (certificate._work_cumulative()
                    - previous._work_cumulative())
            certificate.net_payable = (
                work * (1.0 - (certificate.retention_percent or 0.0) / 100.0)
                + certificate.stockpile_total
                - certificate.advance_recovery
                - certificate.other_deductions)

    def _work_cumulative(self):
        """What the work on this contract has come to, deliveries aside.

        Empty on a certificate that does not exist, which is what the
        first of a series gets back when it asks for the one before it.
        """
        return sum(self.line_ids.mapped('disbursement_cumulative'))

    def _previous_certificate(self):
        """The certificate immediately before this one in the series.

        The latest approved one dated earlier. The first certificate of
        a series has none and this is empty, which reads as zero
        everywhere it is used -- right, since nothing had been released
        before it.
        """
        self.ensure_one()
        if not (self.project_id and self.billing_date):
            return self.browse()
        return self.search(
            self._certificate_series_domain() + [
                ('state', 'in', CONFIRMED_STATES),
                ('billing_date', '<', self.billing_date),
            ], order='billing_date desc, id desc', limit=1)

    # ------------------------------------------------------------------
    # The invoice says what the certificate says
    # ------------------------------------------------------------------
    #: One line, for the certificate.
    #:
    #: The base billed the certificate item by item, and that is not what
    #: a certificate is paid against: the contract pays a certificate as
    #: a whole, for a period, at a figure argued and signed off before it
    #: reaches accounting. Billing the items again re-opens that argument
    #: in the ledger, where a rate typed in the wrong column becomes a
    #: posted entry. The items are already on the certificate, which is
    #: the document the invoice refers to.
    #:
    #: Priced at `disbursement_total` rather than at `total_amount`: the
    #: expected figure is read off the cumulative series, so it carries
    #: what the earlier certificates have already been paid. The total
    #: beside it is this period's measurements taken on their own, and
    #: the two are shown together on the certificate precisely so the
    #: difference is argued there and not here.
    #:
    #: The deductions the base appends -- retention, advance recovery,
    #: other deductions -- are left exactly as they are. They are the
    #: certificate's own figures and they are struck against this line.
    def action_create_account_move(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(self.env._('Approve the certificate first.'))
        if self.move_id:
            return self.action_view_account_move()

        analytic_distribution = self.project_id._get_analytic_distribution()
        invoice_lines = [Command.create({
            'product_id': self._certificate_product().id,
            'name': self.display_name,
            'quantity': 1.0,
            'price_unit': self.disbursement_total,
            'tax_ids': [Command.set(self.tax_ids.ids)],
            'analytic_distribution': analytic_distribution,
        })]
        # Negative commercial lines, the way the base writes them: the
        # deduction is on the invoice to be read, not netted off in
        # silence.
        deductions = [
            (self.env._('Retention Deduction'), self.retention_amount),
            (self.env._('Advance Recovery'), self.advance_recovery),
            (self.env._('Other Deductions'), self.other_deductions),
        ]
        for label, amount in deductions:
            if amount:
                invoice_lines.append(Command.create({
                    'product_id': self._certificate_product().id,
                    'name': label, 'quantity': 1.0, 'price_unit': -amount,
                    'analytic_distribution': analytic_distribution,
                }))

        move = self.env['account.move'].create({
            'move_type': ('out_invoice' if self.billing_type == 'customer'
                          else 'in_invoice'),
            'partner_id': self.partner_id.id,
            'invoice_date': self.billing_date,
            'invoice_origin': self.ref,
            'currency_id': self.currency_id.id,
            'construction_project_id': self.project_id.id,
            'construction_billing_id': self.id,
            'construction_subcontract_id': self.subcontract_id.id,
            'invoice_payment_term_id': (
                self.subcontract_id.payment_term_id.id
                if self.subcontract_id else False),
            'invoice_line_ids': invoice_lines,
        })
        self.write({'move_id': move.id, 'state': 'invoiced'})
        return self.action_view_account_move()

    #: The product every certificate invoice is billed under.
    #:
    #: Created on first use rather than asked for in the settings: there
    #: is one right answer and nobody needs to choose it. Carried by an
    #: xmlid so a second call finds the one already made instead of
    #: filling the catalogue with duplicates, and so renaming it in the
    #: product list does not quietly make a new one.
    def _certificate_product(self):
        product = self.env.ref(
            'aos_construction_ext.product_payment_certificate',
            raise_if_not_found=False)
        if product:
            return product
        Product = self.env['product.product']
        # Only the fields this database actually has. A product carries
        # different fields depending on what is installed -- `sale` brings
        # `invoice_policy`, and asking for it where sales is not installed
        # is not a missing default, it is a ValueError that takes the
        # button down. The first two always exist; the rest are set where
        # they do.
        values = {
            'name': self.env._('Payment Certificate'),
            'type': 'service',
        }
        for name, value in (('purchase_ok', True), ('sale_ok', False)):
            if name in Product._fields:
                values[name] = value
        product = Product.create(values)
        self.env['ir.model.data'].create({
            'name': 'product_payment_certificate',
            'module': 'aos_construction_ext',
            'model': 'product.product',
            'res_id': product.id,
            'noupdate': True,
        })
        return product

    # ------------------------------------------------------------------
    # Formulas on the tooltip
    # ------------------------------------------------------------------
    # Every figure the certificate works out carries its own formula as
    # its help, written in field names and nothing else: hover the label
    # and the arithmetic is there. A sentence explaining a figure is a
    # sentence that can drift from it; the formula cannot, because it is
    # read against the compute directly below it.
    #
    # The base declares these five with no help at all, so they are
    # restated here for the help alone. Odoo merges a redeclared field
    # into the one already defined, so the type, the store and the
    # compute all stay where the base put them.
    #
    # The Arabic is the part that needs care, not the English. A formula
    # is left to right and the page is right to left, so `(Disbursement %
    # - 100)` renders as `(100 - Disbursement %)` once its terms are
    # Arabic words: correct characters, reversed meaning. Each translated
    # formula is isolated left-to-right in the .po file, which is why
    # those strings open with U+2066 and close with U+2069.
    total_amount = fields.Monetary(
        help='Σ Amount + Stockpile Total')
    previous_billed = fields.Monetary(
        help='Net Amount (the last approved certificate before this date)')
    net_amount = fields.Monetary(help='Total Amount')
    retention_amount = fields.Monetary(
        help='(Total Amount - Stockpile Total) × Retention %')
    net_payable = fields.Monetary(
        help='(Σ Cumulative Disbursement - Σ Cumulative Disbursement (previous '
             'certificate)) × (100 - Retention %) + Stockpile Total '
             '- Advance Recovery - Other Deductions')

    # ------------------------------------------------------------------
    # The certificate before this one
    # ------------------------------------------------------------------
    #: What the certificate immediately before this one came to.
    #:
    #: The base summed every approved certificate of the series whatever
    #: its date, which is neither what the field is called nor what the
    #: sheet asks for: a running total was already read twice over, as
    #: the previous cumulative total and as the cumulative disbursement,
    #: and a third copy of it under the heading "previous certificate"
    #: only invited the three to be mistaken for one another.
    #:
    #: It is the one certificate that came before, by date: the latest
    #: approved certificate of the series dated earlier than this one.
    #: The first certificate of a series has none, and reads zero.
    @api.depends('project_id', 'billing_type', 'subcontract_id',
                 'billing_date', 'state')
    def _compute_previous(self):
        for certificate in self:
            if not (certificate.project_id and certificate.billing_date):
                certificate.previous_billed = 0.0
                continue
            # Ordered by date and then by id, so two certificates sharing
            # a date resolve to the one entered later rather than to
            # whichever the database hands over first.
            earlier = self.search(
                certificate._certificate_series_domain() + [
                    ('state', 'in', CONFIRMED_STATES),
                    ('billing_date', '<', certificate.billing_date),
                ], order='billing_date desc, id desc', limit=1)
            certificate.previous_billed = earlier.net_amount

    # ------------------------------------------------------------------
    # Cumulative total
    # ------------------------------------------------------------------
    #: What this series certified before today's certificate. A certificate
    #: is read against what came before it -- how much of the contract is
    #: already spoken for -- and the summary only said what this one is
    #: worth.
    #:
    #: `previous_billed` on the base looks like this figure and is not: it
    #: sums every approved certificate in the series whatever its date, so
    #: one entered out of order reads a later certificate's total as though
    #: it came first. This one stops at this certificate's own date.
    #:
    #: What it sums is each earlier certificate's `disbursement_total`,
    #: not what its lines were measured at. That is what closes the
    #: series on itself: a certificate's disbursement is the cumulative
    #: figure less this, and this is the sum of those disbursements, so
    #: the two telescope -- what the series has released to date is
    #: exactly what the certificates have claimed to date, with no
    #: second way of counting it to drift against.
    #:
    #: It reads a field that is computed from it, one certificate back.
    #: Not a cycle: the domain stops strictly before this certificate's
    #: date, so the chain runs backwards to the first certificate of the
    #: series, whose own figure is zero, and unwinds from there.
    #:
    #: Stored, so the certificate list can sum it per project and sort on
    #: it. That is the only reason: a figure read off other records cannot
    #: be kept correct by `depends` alone, because nothing on this record
    #: changes when a neighbour is approved. `_sync_cumulative_totals`
    #: below is what keeps it honest.
    previous_cumulative_total = fields.Monetary(
        string='Previous Cumulative Total',
        compute='_compute_previous_cumulative_total',
        store=True, currency_field='currency_id',
        help='Σ Total Disbursement (earlier certificates in this series)')

    @api.depends('project_id', 'billing_type', 'subcontract_id',
                 'billing_date')
    def _compute_previous_cumulative_total(self):
        for certificate in self:
            if not (certificate.project_id and certificate.billing_date):
                certificate.previous_cumulative_total = 0.0
                continue
            # The series domain already answers which certificates argue the
            # same contract as this one, and excludes this one.
            earlier = self.search(
                certificate._certificate_series_domain() + [
                    ('state', 'in', CONFIRMED_STATES),
                    ('billing_date', '<', certificate.billing_date),
                ])
            certificate.previous_cumulative_total = sum(
                earlier.mapped('disbursement_total'))

    # ------------------------------------------------------------------
    # Cumulative disbursement
    # ------------------------------------------------------------------
    #: What the project has released on this contract up to and including
    #: this certificate.
    #:
    #: Read off this certificate's own lines rather than off the earlier
    #: certificates, because each line already carries the cumulative
    #: quantity -- everything measured on the item to date. Taking that at
    #: the item's rate and its released share gives the disbursement to
    #: date in one pass, and it stays right even where an item first
    #: appears on a later certificate carrying quantities from before.
    #:
    #: Before retention: everything measured to date at its rate and its
    #: released share, and nothing taken off it. This is the figure the
    #: summary opens on -- what the contract has earned to date is read
    #: first, and the deductions below it are then argued against it.
    cumulative_disbursement_gross = fields.Monetary(
        string='Gross Cumulative Disbursement', currency_field='currency_id',
        compute='_compute_cumulative_disbursement_gross', store=True,
        help='Σ Cumulative Disbursement + Stockpile Total')

    @api.depends('line_ids.disbursement_cumulative', 'stockpile_total')
    def _compute_cumulative_disbursement_gross(self):
        for certificate in self:
            certificate.cumulative_disbursement_gross = sum(
                certificate.line_ids.mapped('disbursement_cumulative')
            ) + certificate.stockpile_total

    def _earlier_stockpiles(self):
        """What the earlier certificates of this series delivered.

        Not shown anywhere; it exists because the two cumulative figures
        on the summary count deliveries differently and the difference
        has to be put back somewhere. The gross figure carries this
        certificate's material only, and the previous total carries the
        earlier certificates whole, deliveries included. Subtracting one
        from the other would take the earlier deliveries off without
        ever having added them.
        """
        self.ensure_one()
        if not (self.project_id and self.billing_date):
            return 0.0
        earlier = self.search(
            self._certificate_series_domain() + [
                ('state', 'in', CONFIRMED_STATES),
                ('billing_date', '<', self.billing_date),
            ])
        return sum(earlier.mapped('stockpile_total'))

    #: The same figure net of retention, and the last line of the summary.
    #: The contract holds a share of every certificate back until the works
    #: are handed over, so what has actually been let go of is the gross
    #: above less that share.
    #:
    #: The percentage is the one typed on this certificate and it is
    #: applied to the whole cumulative figure, not only to this period:
    #: `retention_amount` beside it withholds against this certificate
    #: alone, and the two would disagree on the running figure if this one
    #: deducted the same amount twice over.
    cumulative_disbursement_total = fields.Monetary(
        string='Cumulative Disbursement', currency_field='currency_id',
        compute='_compute_cumulative_disbursement_total', store=True,
        help='Gross Cumulative Disbursement - (Gross Cumulative '
             'Disbursement - Stockpile Total) × Retention %')

    @api.depends('cumulative_disbursement_gross', 'stockpile_total',
                 'retention_percent')
    def _compute_cumulative_disbursement_total(self):
        # The retention is withheld against the work and not against the
        # material, here as everywhere else. Taking the percentage off
        # the whole cumulative figure would withhold against a stockpile
        # that `retention_amount` has already been told to leave alone,
        # and the two would disagree by exactly the share of the
        # material: on a first certificate, where the running figure and
        # the net payable are the same money counted twice, they would
        # read differently and neither would be wrong on its own terms.
        for certificate in self:
            withheld = (
                (certificate.cumulative_disbursement_gross
                 - certificate.stockpile_total)
                * (certificate.retention_percent or 0.0) / 100.0)
            certificate.cumulative_disbursement_total = (
                certificate.cumulative_disbursement_gross - withheld)

    # ------------------------------------------------------------------
    # What the certificate should come to
    # ------------------------------------------------------------------
    #: What this certificate is worth read off the cumulative figures
    #: rather than off its own lines: everything released on the contract
    #: to date, less everything the earlier certificates came to. What is
    #: left is this period's share of it.
    #:
    #: `total_amount` beside it is the same period measured the other way
    #: -- this period's quantities at their rates, item by item. The two
    #: answer the same question from opposite ends of the series, which
    #: is why they are read together: where they disagree, a quantity or
    #: a certificate in the series is wrong, and the total says so in red.
    #:
    #: This is the figure the invoice is drawn for.
    disbursement_total = fields.Monetary(
        string='Total Disbursement', compute='_compute_disbursement_total',
        store=True, currency_field='currency_id',
        help='Gross Cumulative Disbursement - Previous Cumulative Total + Σ Stockpile Total (earlier certificates)')

    @api.depends('cumulative_disbursement_gross',
                 'previous_cumulative_total', 'stockpile_total',
                 'project_id', 'billing_type', 'subcontract_id',
                 'billing_date')
    def _compute_disbursement_total(self):
        for certificate in self:
            # The earlier deliveries are added back because the two
            # figures either side of the subtraction do not count them
            # the same way: the cumulative figure holds this
            # certificate's material only, the previous total holds
            # every earlier certificate in full. Left alone, the
            # subtraction would deduct material the contractor was
            # already paid for, and the invoice would come out short by
            # exactly what was delivered in the periods before.
            certificate.disbursement_total = (
                certificate.cumulative_disbursement_gross
                - certificate.previous_cumulative_total
                + certificate._earlier_stockpiles())

    #: The three cumulative figures have to agree: what the contract has
    #: come to including this certificate, less what it had come to before
    #: it, is what this certificate adds -- and that is its own total.
    #: They are measured along different routes, though. The cumulative
    #: figure is read off this certificate's lines, the previous one off
    #: the earlier certificates' totals, and the certificate's total off
    #: its own lines' current quantities, so a quantity mistyped on an
    #: earlier sheet, a line dropped, or a certificate left out of the
    #: series shows up here as the three no longer reconciling.
    #:
    #: Said in red on the total rather than refused: the figures are
    #: argued on site before they are agreed, and a certificate is allowed
    #: to sit in draft not adding up. It is the surveyor who has to see it.
    cumulative_mismatch = fields.Boolean(
        string='Cumulative Mismatch',
        compute='_compute_cumulative_mismatch',
        help='Total Amount ≠ Total Disbursement')

    @api.depends('total_amount', 'disbursement_total', 'currency_id')
    def _compute_cumulative_mismatch(self):
        for certificate in self:
            expected = certificate.disbursement_total
            # Compared at the currency's own rounding: these are three
            # sums of rounded money, and the last piastre of one of them
            # is not a mistake worth shouting about.
            rounding = certificate.currency_id.rounding or 0.01
            certificate.cumulative_mismatch = bool(float_compare(
                certificate.total_amount, expected,
                precision_rounding=rounding))

    #: What this certificate changing could move. Not only the ones after
    #: it: a certificate moved to an earlier date, or off this project
    #: altogether, leaves the series it came from needing a recount too, so
    #: the peers are collected before the write as well as after.
    def _cumulative_peers(self):
        peers = self.browse()
        for certificate in self:
            if not certificate.project_id:
                continue
            domain = [
                ('project_id', '=', certificate.project_id.id),
                ('billing_type', '=', certificate.billing_type),
            ]
            if certificate.billing_type == 'subcontractor':
                domain.append(
                    ('subcontract_id', '=', certificate.subcontract_id.id))
            peers |= self.search(domain)
        return peers

    #: Recount the series this certificate belongs to.
    #:
    #: `depends` cannot express "every certificate in this series dated
    #: after me", so approving one would otherwise leave the ones after it
    #: reading a total that no longer matches. Invalidate first: the stored
    #: value is in the cache, and the compute would otherwise be skipped as
    #: already up to date.
    def _sync_cumulative_totals(self, peers):
        peers = peers.exists()
        if not peers:
            return
        # Oldest first, and settled one at a time. Each certificate's
        # figure is the sum of the disbursements before it, and its own
        # disbursement is read off that figure -- so a certificate can
        # only be counted once every certificate ahead of it in the
        # series already has been.
        fields_ = ['previous_cumulative_total', 'disbursement_total']
        for peer in peers.sorted(lambda c: (c.billing_date or date.min, c.id)):
            peer.invalidate_recordset(fields_)
            peer._compute_previous_cumulative_total()
            peer._compute_disbursement_total()
            peer.flush_recordset(fields_)

    #: Fields that move somebody else's cumulative total. `line_ids` is in
    #: there because the total is summed from the lines, so editing an
    #: approved certificate's quantities changes what the ones after it
    #: have to carry.
    _CUMULATIVE_TRIGGERS = frozenset({
        'state', 'billing_date', 'project_id', 'billing_type',
        'subcontract_id', 'line_ids',
    })

    def write(self, vals):
        moves_series = bool(self._CUMULATIVE_TRIGGERS & set(vals))
        before = self._cumulative_peers() if moves_series else self.browse()
        result = super().write(vals)
        if moves_series:
            self._sync_cumulative_totals(before | self._cumulative_peers())
        return result

    def unlink(self):
        peers = self._cumulative_peers() - self
        result = super().unlink()
        self._sync_cumulative_totals(peers)
        return result

    # ------------------------------------------------------------------
    # Quantities past the contract
    # ------------------------------------------------------------------
    #: Which items on this certificate have gone past the quantity the
    #: bill contracted for. Named here so the surveyor reads it once, above
    #: the table, instead of hunting a flagged row among hundreds.
    over_contract_warning = fields.Char(
        string='Quantities Past Contract',
        compute='_compute_over_contract_warning',
        help='Items where Cumulative Qty > Contract Qty')

    @api.depends('line_ids.qty_over_contract', 'line_ids.item_no',
                 'line_ids.boq_line_description')
    def _compute_over_contract_warning(self):
        shown = 6
        for cert in self:
            over = cert.line_ids.filtered('qty_over_contract')
            if not over:
                cert.over_contract_warning = False
                continue
            names = [
                line.item_no or line.boq_line_description or '?'
                for line in over[:shown]
            ]
            listed = '\u060c '.join(names)
            if len(over) > shown:
                listed = self.env._('%(items)s and %(rest)s more') % {
                    'items': listed, 'rest': len(over) - shown,
                }
            cert.over_contract_warning = self.env._(
                'Certified past the contracted quantity: %(items)s'
            ) % {'items': listed}

    # ------------------------------------------------------------------
    # Advance recovery
    # ------------------------------------------------------------------
    advance_outstanding = fields.Monetary(
        string='Advance Outstanding', compute='_compute_advance_outstanding',
        currency_field='currency_id',
        help='Advance - Σ Advance Recovery (earlier certificates)')
    advance_recovery = fields.Monetary(
        compute='_compute_advance_recovery', store=True, readonly=False,
        help='min(Σ Amount × Advance ÷ Contract Value, '
             'Advance Outstanding)')

    def _advance_source(self):
        """Who paid the advance and how much of the contract it covers."""
        self.ensure_one()
        if self.billing_type == 'subcontractor' and self.subcontract_id:
            contract = self.subcontract_id
            return contract.advance_amount, contract.contract_value
        return self.project_id.advance_amount, self.project_id.contract_value

    def _advance_outstanding(self):
        """Advance left to recover before this certificate."""
        self.ensure_one()
        advance, _value = self._advance_source()
        recovered = sum(self.search(
            self._certificate_series_domain() +
            [('state', 'in', CONFIRMED_STATES)]).mapped('advance_recovery'))
        return max(advance - recovered, 0.0)

    @api.depends('billing_type', 'subcontract_id.advance_amount',
                 'project_id.advance_amount', 'previous_billed')
    def _compute_advance_outstanding(self):
        for record in self:
            record.advance_outstanding = record._advance_outstanding()

    # Sums the lines rather than reading total_amount: the base computes the
    # total and the net payable together, so reading the total here would ask
    # for a figure that is still being computed and get a zero back -- leaving
    # the net payable with no recovery deducted.
    #
    # Depending on stored fields only matters just as much: a stored field
    # that leans on a computed one that is not stored never gets recomputed.
    @api.depends('line_ids.amount', 'billing_type',
                 'subcontract_id.advance_amount',
                 'subcontract_id.contract_value', 'project_id.advance_amount',
                 'project_id.contract_value')
    def _compute_advance_recovery(self):
        for record in self:
            advance, contract_value = record._advance_source()
            if not advance or not contract_value:
                record.advance_recovery = 0.0
                continue
            certified = sum(record.line_ids.mapped('amount'))
            due = float_round(
                certified * advance / contract_value,
                precision_rounding=record.currency_id.rounding or 0.01)
            record.advance_recovery = min(due, record._advance_outstanding())

    @api.constrains('advance_recovery')
    def _check_advance_recovery(self):
        for record in self:
            outstanding = record._advance_outstanding()
            if float_compare(record.advance_recovery, outstanding,
                             precision_digits=2) > 0:
                raise ValidationError(self.env._(
                    'Recovering %(recovery)s exceeds the %(outstanding)s of '
                    'advance still outstanding on this contract.',
                    recovery=record.advance_recovery,
                    outstanding=outstanding))


class ConstructionRABillingFrozen(models.Model):
    """An approved certificate is frozen, its lines included.

    From approval on, the certificate is what the client or the
    subcontractor is owed: it counts in the certified revenue and the
    certified subcontract cost, it caps what the next certificate may
    measure, and once invoiced it stands behind an accounting entry. The way
    back is to cancel it and reset it to draft, both of which the chatter
    records.
    """
    _inherit = 'construction.ra.billing'

    def _approved_certificate_message(self):
        # Spelled out inside ``_()`` so the term is picked up for translation.
        return self.env._(
            'This certificate is approved and counted against the contract, '
            'so it can no longer be edited. Cancel it and reset it to draft '
            'to change it:')

    def write(self, vals):
        # The state, the invoice the button stamps on the record and the
        # number the sequence assigns are the workflow's own, not a person's.
        if typed_fields(self, vals, unlocked=('state', 'move_id', 'ra_number')):
            frozen = self.filtered(
                lambda billing: billing.state in CONFIRMED_STATES)
            if frozen:
                refuse(frozen, self._approved_certificate_message())
        return super().write(vals)


class ConstructionRABillingFromBoq(models.Model):
    """Measuring a certificate against whole bills of quantities.

    A certificate is written against the bill: the surveyor goes down the
    items in order and writes this period's quantity next to each one.
    Picking those items back one at a time out of a dialog is not how the
    sheet is read - so the bills themselves are picked here, and every item
    on them is laid out below ready to be measured.
    """
    _inherit = 'construction.ra.billing'

    boq_ids = fields.Many2many(
        'construction.boq', string='Bills of Quantities',
        domain="[('project_id', '=', project_id)]",
        help='Every item of the bills picked here is listed below, ready '
             'for this period\'s quantity. Pick several and their items are '
             'listed together, in the order each bill carries them.')

    customer_billing_id = fields.Many2one(
        'construction.ra.billing', string='Customer Certificate',
        copy=False,
        domain="[('project_id', '=', project_id), "
               "('billing_type', '=', 'customer')]",
        help='The client certificate this subcontractor is being measured '
             'against. Picking one lists the same items below with no '
             'quantity, so only what this subcontractor did is written in.')

    @api.onchange('customer_billing_id')
    def _onchange_customer_billing_id(self):
        """Lay out what the client was certified for, for the sub to price.

        The subcontractor's certificate covers the same work the client's
        does - the same items, in the same order - and the only question
        being answered is how much of each this particular sub did. So the
        items arrive with no current quantity on them at all: an empty
        column to measure into, not a figure to correct down.

        What arrives is the bill item behind each of the client's lines,
        read the way a subcontractor certificate reads it - the cost rate,
        not the sale rate, and the quantity this sub was certified for
        before, not what the client was.
        """
        source = self.customer_billing_id._origin
        if not source:
            return
        Line = self.env['construction.ra.billing.line']
        on_certificate = self.line_ids.boq_line_id._origin
        # The bill items behind the client's lines, not the lines: a client
        # certificate may measure the same item on two lines - split across
        # locations, or billed twice in one period - and the subcontractor
        # is measured against the item once. Listing it twice would double
        # his cumulative quantity and pay him twice for the same work.
        items = source.line_ids.boq_line_id._origin - on_certificate
        if not items:
            return
        certified_before = self._certified_before(items)
        lines = self.line_ids
        for item in items:
            values = self._boq_line_values(item, certified_before)
            # Nothing of this period is measured yet - that is the point.
            values['qty_current'] = 0.0
            lines |= Line.new(values)
        self.line_ids = lines
        self._relayout_lines()

        skipped = len(source.line_ids.filtered(
            lambda line: not line.boq_line_id._origin))
        if skipped:
            return {'warning': {
                'title': self.env._('Items written by hand'),
                'message': self.env._(
                    '%(count)s line(s) of %(certificate)s are not measured '
                    'against a bill item, so there is no subcontractor rate '
                    'to read for them. Add those by hand.',
                    count=skipped, certificate=source.display_name),
            }}

    def _certified_before(self, boq_lines, kind='work'):
        """What the earlier certificates of this series measured, per item.

        Per sheet, not per item alone. An item carries two running
        quantities that have nothing to do with each other: how much of
        it has been built, and how much material for it has been
        delivered. Counting one against the other would open a stockpile
        line at the quantity the work has reached, and claim as
        delivered everything that was ever built.

        Read in one go rather than item by item: a bill runs to hundreds of
        items and this is answered while someone waits on the form.
        """
        self.ensure_one()
        domain = [
            ('boq_line_id', 'in', boq_lines.ids),
            ('kind', '=', kind),
            ('billing_id.state', 'in', CONFIRMED_STATES),
            ('billing_id.billing_type', '=', self.billing_type),
        ]
        if self._origin:
            domain.append(('billing_id', '!=', self._origin.id))
        if self.billing_type == 'subcontractor' and self.subcontract_id:
            domain.append(
                ('billing_id.subcontract_id', '=', self.subcontract_id.id))
        groups = self.env['construction.ra.billing.line']._read_group(
            domain, ['boq_line_id'], ['qty_current:sum'])
        return {item.id: measured for item, measured in groups}

    def _boq_line_values(self, boq_line, certified_before):
        """A certificate line as the bill item defines it.

        The same reading the by-hand onchange does, so an item picked one at
        a time and an item that arrived with its bill land identically.
        """
        self.ensure_one()
        rate = boq_line.unit_rate if self.billing_type == 'customer' \
            else (boq_line.cost_rate or boq_line.unit_rate)
        return {
            'boq_line_id': boq_line.id,
            'boq_id': boq_line.boq_id.id,
            'item_no': boq_line.item_no,
            'product_id': boq_line.product_id.id,
            'boq_line_description': boq_line.description,
            'work_type': boq_line.work_type,
            'uom_id': boq_line.uom_id.id,
            'wbs_id': boq_line.wbs_id.id,
            'boq_qty': boq_line.qty,
            'unit_rate': rate,
            'qty_previous': certified_before.get(boq_line.id, 0.0),
        }

    @api.onchange('boq_ids')
    def _onchange_boq_ids(self):
        # Everything is read through ``_origin``. While a form is open the
        # certificate is a record that does not exist yet, and Odoo hands an
        # unsaved record its x2many values as new records too - so the bill
        # picked here arrives as a copy of bill 35, not as bill 35, and it
        # matches nothing the lines point at. The origins are the real rows.
        bills = self.boq_ids._origin
        on_certificate = self.line_ids.boq_line_id._origin

        # Taking a bill off the certificate takes its items off with it -
        # but never an item someone has already measured. That one keeps its
        # figure and keeps its bill on the certificate; emptying the quantity
        # is what releases it.
        taken_off = on_certificate.boq_id - bills
        measured = taken_off.filtered(lambda bill: any(
            line.qty_current for line in self.line_ids
            if line.boq_line_id._origin.boq_id == bill))
        dropped = taken_off - measured
        if dropped:
            self.line_ids -= self.line_ids.filtered(
                lambda line: line.boq_line_id._origin.boq_id in dropped)
        if measured:
            self.boq_ids |= measured
            bills |= measured

        # A bill taken off the certificate takes its deliveries with it:
        # the item is no longer pickable, so a line still pointing at it
        # would be unreachable from the column that made it.
        dropped_stock = self.stockpile_ids.filtered(
            lambda line: line.boq_line_id._origin.boq_id in dropped)
        if dropped_stock:
            self.stockpile_ids -= dropped_stock

        # Only the work sheet is laid out from the bills. Every item of
        # every bill is measured sooner or later, so listing them all is
        # the sheet the surveyor works down; a delivery is the opposite,
        # a few items at a time and most periods none at all. Laying the
        # whole bill out there would bury the two lines that matter under
        # hundreds of empty ones, so the stockpile starts empty and the
        # items are picked -- from these bills only, which is what the
        # domain on the column enforces.
        items = bills.line_ids.filtered(
            lambda item: not item.is_section) - on_certificate
        if items:
            # Assigning a recordset rather than a list of commands: on a
            # certificate that has not been saved yet, commands are
            # applied to an empty value and the lines already on the form
            # would go.
            certified_before = self._certified_before(items, 'work')
            lines = self.line_ids
            for item in items:
                values = self._boq_line_values(item, certified_before)
                values['kind'] = 'work'
                lines |= self.env['construction.ra.billing.line'].new(values)
            self.line_ids = lines

        # Whatever the pick changed, a bill added or a bill taken off,
        # both sheets are laid out again around what is left on them.
        for sheet, kind in self.SHEETS:
            self._relayout_lines(sheet, kind)

        if measured:
            return {'warning': {
                'title': self.env._('Quantities already measured'),
                'message': self.env._(
                    'Items of %(bills)s already carry a quantity on this '
                    'certificate, so the bill stays on it. Empty those '
                    'quantities first to take it off.',
                    bills=', '.join(measured.mapped('display_name'))),
            }}


class ConstructionRABillingLayout(models.Model):
    """Laying several bills out one after another on one certificate.

    A certificate measured against two bills is read as two sheets bound
    together: the bill is named, its items run under that name, and the
    bill is footed before the next one starts. The lines carry that shape
    themselves -- a heading line and a total line per bill -- because the
    sheet is printed, exported and read from the form, and a shape that
    lives only in the form is a shape the printout loses.

    One bill needs none of it. A heading over the whole sheet names what
    the whole sheet already is, so the scaffolding appears only once a
    second bill does.
    """
    _inherit = 'construction.ra.billing'

    #: Bill headings and bill totals: the lines that are not work.
    SCAFFOLDING = ('line_section', 'line_subtotal')

    #: How many bills the certificate is measured against.
    #:
    #: Counted into a field because the form has to ask the question and
    #: cannot count for itself: the client evaluates a view's `invisible`
    #: with a small Python of its own that has no `len`, so `len(boq_ids)`
    #: compiles, loads, and then takes the whole form down the first time
    #: it is rendered.
    boq_count = fields.Integer(
        string='Bills Picked', compute='_compute_boq_count',
        help='How many bills this certificate is measured against.')

    @api.depends('boq_ids')
    def _compute_boq_count(self):
        for certificate in self:
            certificate.boq_count = len(certificate.boq_ids)

    #: The two sheets, by the field that holds each and the kind of line
    #: it carries. Everything that lays a sheet out walks this.
    SHEETS = (('line_ids', 'work'), ('stockpile_ids', 'stockpile'))

    def _relayout_lines(self, sheet='line_ids', kind='work'):
        """Order one sheet bill by bill, each headed and footed.

        Written for the form. The lines arrive as unsaved records while a
        certificate is open, so they are assembled as a recordset and
        assigned whole rather than through commands -- commands against an
        unsaved x2many are applied to an empty value and take the rest of
        the lines with them.
        """
        self.ensure_one()
        Line = self.env['construction.ra.billing.line']
        on_sheet = self[sheet]
        items = on_sheet.filtered(lambda line: not line.display_type)

        # The bills in the order their items were laid out, which is the
        # order they were picked. An item written by hand carries no bill
        # and belongs to no heading.
        bills = []
        for line in items:
            if line.boq_id and line.boq_id not in bills:
                bills.append(line.boq_id)

        if len(bills) < 2:
            if len(items) != len(on_sheet):
                self[sheet] = items
            self._renumber_lines(items)
            return

        # Reuse the heading and total already on the certificate where
        # there is one: dropping and recreating them would lose the order
        # a surveyor had dragged them into, and churn the ids for nothing.
        kept = {
            (line.display_type, line.boq_id): line
            for line in on_sheet if line.display_type
        }

        ordered = Line.browse()
        for bill in bills:
            heading = kept.get(('line_section', bill))
            if not heading:
                heading = Line.new(self._scaffolding_values(
                    'line_section', bill, kind))
            else:
                heading.boq_line_description = bill.display_name
            ordered |= heading

            ordered |= items.filtered(lambda line: line.boq_id == bill)

            total = kept.get(('line_subtotal', bill))
            if not total:
                total = Line.new(self._scaffolding_values(
                    'line_subtotal', bill, kind))
            else:
                total.boq_line_description = self._bill_total_label(bill)
            ordered |= total

        # Items written by hand go last, under no heading: they belong to
        # no bill and inventing one for them would say they do.
        ordered |= items.filtered(lambda line: not line.boq_id)

        self[sheet] = ordered
        self._renumber_lines(ordered)

    def _bill_total_label(self, bill):
        return self.env._('Total of %(bill)s', bill=bill.display_name)

    def _scaffolding_values(self, display_type, bill, kind='work'):
        """A heading or a total line for one bill, on one sheet.

        `boq_line_description` is required on the base line and is what
        the row reads, so it carries the name either way.
        """
        self.ensure_one()
        return {
            'display_type': display_type,
            'kind': kind,
            'boq_id': bill.id,
            'boq_line_description': (
                bill.display_name if display_type == 'line_section'
                else self._bill_total_label(bill)),
        }

    def _renumber_lines(self, lines):
        """Space the sequence out so a line dragged in has room to land."""
        for position, line in enumerate(lines, start=1):
            line.sequence = position * 10

    def _relayout_saved_lines(self, sheet='line_ids', kind='work'):
        """The same shape, on a certificate that is already in the table.

        `_relayout_lines` above is written for the form: it assembles the
        lines as unsaved records and assigns the lot, which is the only
        way an x2many under an open form can be reordered. On a saved
        certificate that does nothing useful -- the assignment creates
        the missing lines but the recordset it was built from no longer
        refers to them, so the renumbering that follows writes to records
        the database never sees and every line keeps its default
        sequence. The scaffolding ends up stacked at the top of the sheet
        instead of around the items it belongs to.

        So the saved case is written out separately: create what is
        missing, delete what no longer belongs, and write the order.
        """
        self.ensure_one()
        Line = self.env['construction.ra.billing.line']
        on_sheet = self[sheet]
        items = on_sheet.filtered(lambda line: not line.display_type)
        scaffolding = on_sheet - items

        bills = []
        for line in items:
            if line.boq_id and line.boq_id not in bills:
                bills.append(line.boq_id)

        if len(bills) < 2:
            # One bill, or items written by hand: a heading over the
            # whole sheet names what the whole sheet already is.
            scaffolding.unlink()
            self._renumber_lines(items)
            return

        kept = {
            (line.display_type, line.boq_id): line for line in scaffolding
        }
        ordered = []
        for bill in bills:
            for row_kind in ('line_section', 'line_subtotal'):
                line = kept.pop((row_kind, bill), None)
                if line is None:
                    line = Line.create(dict(
                        self._scaffolding_values(row_kind, bill, kind),
                        billing_id=self.id))
                else:
                    # Re-stated every time: a bill renamed after its
                    # heading was written would otherwise keep the old
                    # name on the sheet.
                    line.boq_line_description = (
                        bill.display_name if row_kind == 'line_section'
                        else self._bill_total_label(bill))
                if row_kind == 'line_section':
                    ordered.append(line)
                    ordered.extend(
                        items.filtered(lambda i: i.boq_id == bill))
                else:
                    ordered.append(line)

        # Items written by hand go last, under no heading.
        ordered.extend(items.filtered(lambda line: not line.boq_id))
        # Whatever is still in `kept` heads a bill that has come off the
        # certificate since it was written.
        for line in kept.values():
            line.unlink()

        self._renumber_lines(ordered)

    def action_relayout_lines(self):
        """Re-order the sheet from the button above the table.

        Adding an item by hand puts it at the end of the sheet, after the
        total of the last bill. Odoo gives no hook to place it under its
        own heading as it is typed -- the line is not finished until the
        row is left -- so re-ordering is asked for rather than guessed at.
        """
        for certificate in self:
            for sheet, kind in self.SHEETS:
                certificate._relayout_saved_lines(sheet, kind)
        return True


class ConstructionRABillingLine(models.Model):
    _inherit = 'construction.ra.billing.line'
    _order = 'sequence, id'

    # What a certificate line is measured against is the bill item and its
    # description; a product record behind it is a convenience for the
    # invoice, and a surveyed sheet does not carry one for every item. The
    # base module makes it required, which stops a whole bill from being
    # laid out at once.
    product_id = fields.Many2one(string='Product / Service', required=False)

    # ------------------------------------------------------------------
    # Work, or material standing on site
    # ------------------------------------------------------------------
    #: Which sheet the line belongs to.
    #:
    #: A certificate argues two things against the same bills: the work
    #: measured this period, and the material delivered for work not done
    #: yet. They are read on separate tabs and totalled separately, but
    #: they are the same shape all the way down -- the same bill item, the
    #: same rate, the same released share, the same headings between
    #: bills -- so they are the same model with a flag, not two models
    #: with one copied from the other. A second model would have meant a
    #: second copy of every formula on this one, free to drift from it.
    kind = fields.Selection([
        ('work', 'Work'),
        ('stockpile', 'Stockpile'),
    ], string='Line Kind', default='work', required=True, index=True,
        help='Work is measured this period. Stockpile is material '
             'delivered to site and not yet built in.')

    # ------------------------------------------------------------------
    # Bills laid out one after another
    # ------------------------------------------------------------------
    #: A certificate measured against several bills reads them one after
    #: the other, each under its own heading and footed before the next
    #: begins -- the way the surveyed sheet is written. Three things make
    #: that possible: an order the lines keep, a kind that says whether a
    #: line is an item or part of the scaffolding around one, and the bill
    #: each line belongs to.

    #: The base left the lines unordered, so they came back in whatever
    #: order the database handed them over and a heading could not be kept
    #: above the items it heads. Ordered now, and the handle makes the
    #: order the surveyor's to change.
    sequence = fields.Integer(default=10)

    #: What kind of line this is. An item is the normal case and carries
    #: no type at all, which is how Odoo's own section lines read: the
    #: field is false on everything that is really a line of work.
    display_type = fields.Selection([
        ('line_section', 'Bill Heading'),
        ('line_subtotal', 'Bill Total'),
    ], default=False, copy=True)

    #: The bill this line belongs to. Taken from the item it measures,
    #: and set outright on the lines that measure nothing -- a heading and
    #: a total belong to a bill without carrying one of its items.
    #: A plain field, not a computed one, and that is a bug fixed rather
    #: than a preference. As a compute with `readonly=False` it looked
    #: writable and was not: Odoo runs the compute after the create
    #: whatever was passed in, the compute had nothing to read on a line
    #: with no item behind it, and the bill handed to a heading was
    #: overwritten with nothing on its way to the database. Every heading
    #: came out belonging to no bill, so every bill's total footed an
    #: empty group and read zero.
    #:
    #: Filled wherever a line is made: `_boq_line_values` for an item,
    #: `_scaffolding_values` for a heading or a total, and the onchange
    #: below for a line typed into the sheet by hand.
    boq_id = fields.Many2one(
        'construction.boq', string='Bill', index=True,
        help='The bill this line belongs to.')

    @api.onchange('boq_line_id')
    def _onchange_boq_line_bill(self):
        if self.boq_line_id:
            self.boq_id = self.boq_line_id.boq_id

    #: Filled on the way into the database, whatever route the line came
    #: by.
    #:
    #: The onchange above covers a line typed into the form, and
    #: `_boq_line_values` covers one laid out from a bill. Neither
    #: covers a line created straight through the ORM: an import, an RPC
    #: call, a duplicated certificate, a migration. Those arrived with
    #: the bill item filled and the bill empty, and the line then
    #: belonged to no bill at all -- which, on a certificate measured
    #: against two of them, put it in no group and made every bill's
    #: total read the same wrong figure: the footing of everything that
    #: belonged nowhere.
    #:
    #: Backfilling it once per upgrade was treating the symptom; a line
    #: that knows its item knows its bill, so it is settled here, once,
    #: for every way a line can be made.
    def _fill_bill_from_item(self, vals):
        if vals.get('boq_id') or not vals.get('boq_line_id'):
            return vals
        item = self.env['construction.boq.line'].browse(vals['boq_line_id'])
        if item.exists() and item.boq_id:
            vals = dict(vals, boq_id=item.boq_id.id)
        return vals


    #: What the item reached on *this* sheet before this certificate.
    #:
    #: The base answers the same question without asking which sheet,
    #: so an item picked by hand on the stockpile opened at the quantity
    #: the work had reached: 360 cubic metres built became 360 delivered,
    #: on a line where nobody had said anything had arrived. The two
    #: running quantities are unrelated and each is counted against its
    #: own kind.
    #:
    #: The whole method is restated rather than called and corrected:
    #: the base sets the previous quantity as its last act, so calling
    #: it first and overwriting after would run the wrong search every
    #: time an item is picked.
    @api.onchange('boq_line_id')
    def _onchange_boq_line_id(self):
        if not self.boq_line_id:
            return
        item = self.boq_line_id
        certificate = self.billing_id
        self.product_id = item.product_id
        self.boq_line_description = item.description
        self.work_type = item.work_type
        self.uom_id = item.uom_id
        self.boq_qty = item.qty
        self.unit_rate = (
            item.unit_rate if certificate.billing_type == 'customer'
            else (item.cost_rate or item.unit_rate))
        self.wbs_id = item.wbs_id

        domain = [
            ('boq_line_id', '=', item._origin.id),
            ('kind', '=', self.kind),
            ('billing_id', '!=', certificate._origin.id or 0),
            ('billing_id.state', 'in', CONFIRMED_STATES),
            ('billing_id.billing_type', '=', certificate.billing_type),
        ]
        if certificate.billing_type == 'subcontractor' \
                and certificate.subcontract_id:
            domain.append(('billing_id.subcontract_id', '=',
                           certificate.subcontract_id._origin.id))
        earlier = self.env['construction.ra.billing.line'].search(domain)
        self.qty_previous = sum(earlier.mapped('qty_current'))

    # The four figures the base works out on a line, restated for their
    # help alone: each one carries its own formula, the same way the
    # certificate's figures do above. Odoo merges a redeclared field into
    # the one already defined, so nothing but the help changes.
    qty_cumulative = fields.Float(help='Prev. Qty + Current Qty')
    qty_remaining = fields.Float(help='Contract Qty - Cumulative Qty')
    progress_percent = fields.Float(
        help='Cumulative Qty ÷ Contract Qty × 100')
    amount = fields.Monetary(help='Current Qty × Unit Rate')

    #: What the three money columns show. On an item they show the item;
    #: on a bill's total line they show that bill's footing.
    #:
    #: Separate fields rather than the figures themselves, and that is the
    #: whole reason they exist. A total line reading `disbursement_due`
    #: would need `disbursement_due` to depend on its siblings' -- on
    #: itself, one record removed -- and Odoo cannot order a recompute
    #: against a cycle. These depend on the stored figures instead, which
    #: are settled before anything here is asked for, so the dependency
    #: runs one way only.
    #:
    #: Quantities are deliberately not footed per bill. One bill mixes
    #: square metres, cubic metres and kilogrammes, so a quantity under
    #: its heading would add units that do not add.
    amount_display = fields.Monetary(
        string='Amount', compute='_compute_line_display',
        currency_field='currency_id', help='Current Qty × Unit Rate')
    due_display = fields.Monetary(
        string='Disbursement Due', compute='_compute_line_display',
        currency_field='currency_id',
        help='(Current Qty × Unit Rate × Disbursement %) '
             '+ (Prev. Qty × Unit Rate × (Disbursement % - 100))')
    cumulative_display = fields.Monetary(
        string='Cumulative Disbursement', compute='_compute_line_display',
        currency_field='currency_id',
        help='Cumulative Qty × Unit Rate × Disbursement %')

    SUMMED = [
        ('amount_display', 'amount'),
        ('due_display', 'disbursement_due'),
        ('cumulative_display', 'disbursement_cumulative'),
    ]

    @api.depends('display_type', 'kind', 'sequence', 'amount',
                 'disbursement_due', 'disbursement_cumulative',
                 'billing_id.line_ids.amount',
                 'billing_id.line_ids.disbursement_due',
                 'billing_id.line_ids.disbursement_cumulative',
                 'billing_id.line_ids.sequence',
                 'billing_id.line_ids.display_type',
                 'billing_id.stockpile_ids.amount',
                 'billing_id.stockpile_ids.disbursement_due',
                 'billing_id.stockpile_ids.disbursement_cumulative',
                 'billing_id.stockpile_ids.sequence',
                 'billing_id.stockpile_ids.display_type')
    def _compute_line_display(self):
        """A total foots the run of items above it.

        Read off the sheet in the order it is printed rather than by
        grouping on the bill, and that is deliberate. The grouped
        version answered a different question -- what does this bill
        come to -- and the two drift apart the moment a row's bill is
        missing or wrong: a total then footed a group that was not the
        one above it, or an empty one, and read somebody else's figure
        or zero while the items it sat under were plainly there.

        This cannot drift, because it is the same reading the eye makes:
        start at a heading, add the items, stop at the total. A heading
        begins a run and a total ends one.
        """
        stored_names = [stored for _shown, stored in self.SUMMED]
        blank = dict.fromkeys(stored_names, 0.0)

        # Walked once per certificate and sheet rather than once per
        # total line: a certificate runs to hundreds of items, and this
        # is answered while someone waits on the form.
        footings = {}
        for certificate in self.billing_id:
            for sheet in ('line_ids', 'stockpile_ids'):
                running = dict(blank)
                for line in certificate[sheet].sorted(
                        lambda row: (row.sequence, row.id)):
                    if not line.display_type:
                        for stored in stored_names:
                            running[stored] += line[stored]
                    elif line.display_type == 'line_subtotal':
                        footings[line.id] = running
                        running = dict(blank)
                    else:
                        # A heading starts the next bill's run.
                        running = dict(blank)

        for line in self:
            if line.display_type == 'line_subtotal':
                totals = footings.get(line.id, blank)
                for shown, stored in self.SUMMED:
                    line[shown] = totals[stored]
            elif line.display_type:
                # A heading foots nothing; its row stays empty.
                for shown, _stored in self.SUMMED:
                    line[shown] = 0.0
            else:
                for shown, stored in self.SUMMED:
                    line[shown] = line[stored]

    #: Whether this line has now been certified past the quantity the bill
    #: contracted for. Shown rather than enforced - see _check_quantity.
    qty_over_contract = fields.Boolean(
        string='Over contract', compute='_compute_qty_over_contract',
        store=True,
        help='Cumulative Qty > Contract Qty')

    @api.depends('qty_cumulative', 'boq_qty')
    def _compute_qty_over_contract(self):
        """Compare at the three decimals a quantity is actually kept to.

        The base module compared the floats directly, so an item certified
        to exactly its contracted quantity could be called over on nothing
        more than a rounding remainder.
        """
        for line in self:
            line.qty_over_contract = bool(line.boq_qty) and float_compare(
                line.qty_cumulative, line.boq_qty, precision_digits=3) > 0

    def _check_quantity(self):
        """Say that a line passed its contracted quantity; do not refuse it.

        The base module raises here, and refuses the whole certificate
        without naming the line or the figures. On a certificate laid out
        from the bills in one go - hundreds of items, carrying whatever
        earlier certificates already measured - that is a wall: the site
        cannot tell which item is being objected to.

        Made a warning at the client's request. What the line is worth is
        `qty_over_contract`; the form marks those rows and the certificate
        names them above the table, so the surveyor decides.

        Left undecorated on purpose. Odoo collects constraints with
        getmembers, keeping only what carries a _constrains attribute, so an
        override without the decorator takes the name off the list rather
        than leaving the parent's to be called behind it.
        """
        return

    #: The number the item carries on the bill of quantities. The site, the
    #: surveyor and the authority all call the item by this number rather
    #: than by its description, so the certificate has to read the same way
    #: the sheet does. It is filled from the item it measures, and typing it
    #: is the other way round: the item is looked up and pulled in.
    item_no = fields.Char(
        string='Item No.', index=True,
        help='The number of the item on the bill of quantities. Type a '
             'number here and the item it belongs to is filled in below.')

    #: The share of this item's amount that is actually paid out. A hundred
    #: is the whole of it, which is what a line is worth until someone says
    #: otherwise -- so a certificate nobody touches disburses exactly what it
    #: certifies.
    disbursement_percent = fields.Float(
        string='Disbursement %', default=100.0,
        help='Typed, not computed. The share of the item that is paid '
             'out: 100 is all of it.')
    #: What the item is owed on this certificate: the period's work at the
    #: released share, less what the earlier periods were already paid
    #: above that share.
    #:
    #: The second half is a correction and it is negative. The share is
    #: typed once and governs the item as a whole, so lowering it to 90
    #: says nine tenths of everything measured on the item was owed --
    #: including the quantity the earlier certificates already paid at
    #: full. The tenth they overpaid comes back here, as the previous
    #: quantity at the rate at the share less a hundred.
    #:
    #: Written out, the two halves are the item's cumulative quantity at
    #: its share less what was paid before it: the certificate asks what
    #: the item is owed to date and settles the difference. An item left
    #: at a hundred owes nothing back, so the half is zero and the line
    #: is simply its period at the rate.
    disbursement_due = fields.Monetary(
        string='Disbursement Due', compute='_compute_disbursement_due',
        store=True, currency_field='currency_id',
        help='(Current Qty × Unit Rate × Disbursement %) '
             '+ (Prev. Qty × Unit Rate × (Disbursement % - 100))')

    @api.depends('qty_current', 'qty_previous', 'unit_rate',
                 'disbursement_percent')
    def _compute_disbursement_due(self):
        for line in self:
            released = line.disbursement_percent / 100.0
            line.disbursement_due = (
                line.qty_current * line.unit_rate * released
                - line.qty_previous * line.unit_rate * (1.0 - released))

    #: The same share taken on everything measured on the item to date
    #: rather than on the period alone. `amount` above is this period's
    #: work -- the current quantity at the rate -- so `disbursement_due`
    #: answers what this certificate releases. This answers what has been
    #: released on the item altogether, which is what the certificate is
    #: argued on: the cumulative quantity carries the earlier certificates'
    #: measurements with it.
    disbursement_cumulative = fields.Monetary(
        string='Cumulative Disbursement',
        compute='_compute_disbursement_cumulative',
        store=True, currency_field='currency_id',
        help='Cumulative Qty × Unit Rate × Disbursement %')

    @api.depends('qty_cumulative', 'unit_rate', 'disbursement_percent')
    def _compute_disbursement_cumulative(self):
        for line in self:
            line.disbursement_cumulative = (
                line.qty_cumulative * line.unit_rate
                * line.disbursement_percent / 100.0)

    #: What the earlier certificates of this series held back on this item:
    #: each of them released a share and left the rest, and those leftovers
    #: add up until a later certificate releases them. An item on its first
    #: certificate has nothing held back behind it, so it reads zero -- and
    #: the share being typed on this line is not counted, because what this
    #: certificate holds back is not yet owed from anywhere.
    disbursement_percent_remaining = fields.Float(
        string='Remaining Disbursement %',
        compute='_compute_disbursement_percent_remaining',
        help='Σ (100 - Disbursement %) '
             '(earlier certificates carrying this item)')

    def _disbursement_held_back_before(self):
        """What earlier certificates held back on each item, per certificate.

        A certificate line that released 60 held 40 back, so the figure is
        a hundred per earlier line less what those lines released.

        Read in one query per certificate rather than item by item: a
        certificate runs to hundreds of items and this is answered while
        someone waits on the form.
        """
        held_back = {}
        for billing in self.billing_id:
            on_certificate = self.filtered(
                lambda line: line.billing_id == billing)
            for sheet_kind in set(on_certificate.mapped('kind')):
                self._held_back_for(
                    held_back, billing,
                    on_certificate.filtered(
                        lambda line: line.kind == sheet_kind),
                    sheet_kind)
        return held_back

    def _held_back_for(self, held_back, billing, lines, kind):
        """One certificate, one sheet: what its items were withheld by.

        Split by sheet because the two are unrelated. What the work held
        back on an item says nothing about what the stockpile did, and
        one read across both would answer each with the other's.
        """
        items = lines.boq_line_id._origin
        if items:
            domain = [
                ('boq_line_id', 'in', items.ids),
                ('kind', '=', kind),
                ('billing_id.state', 'in', CONFIRMED_STATES),
                ('billing_id.billing_type', '=', billing.billing_type),
            ]
            # An unsaved certificate is not one of the earlier ones, and has
            # no id to exclude itself by.
            if billing._origin:
                domain.append(('billing_id', '!=', billing._origin.id))
            if billing.billing_type == 'subcontractor' \
                    and billing.subcontract_id:
                domain.append(('billing_id.subcontract_id', '=',
                               billing.subcontract_id._origin.id))
            groups = self.env['construction.ra.billing.line']._read_group(
                domain, ['boq_line_id'],
                ['disbursement_percent:sum', '__count'])
            for item, released, counted in groups:
                held_back[(billing, kind, item.id)] = (
                    100.0 * counted - released)

    @api.depends('boq_line_id', 'kind', 'billing_id.state',
                 'billing_id.billing_type', 'billing_id.subcontract_id')
    def _compute_disbursement_percent_remaining(self):
        held_back = self._disbursement_held_back_before()
        for line in self:
            item = line.boq_line_id._origin
            # Left unclamped on purpose: an earlier certificate that released
            # more than all of an item reads negative, and that is the figure
            # someone needs to see.
            line.disbursement_percent_remaining = held_back.get(
                (line.billing_id, line.kind, item.id), 0.0)

    @api.onchange('boq_line_id')
    def _onchange_boq_line_item_no(self):
        """Keep the number in step with the item picked from the list."""
        if self.boq_line_id:
            self.item_no = self.boq_line_id.item_no

    @api.onchange('item_no')
    def _onchange_item_no(self):
        """Typing the number off the sheet pulls its item in.

        The surveyor works down a paper sheet that names items by number,
        not by description, so the number is the quickest way in. It is
        looked up among the bills the certificate is measured against -- or
        across the project's bills where none have been picked -- and only a
        single match fills the line: two items sharing a number is the sheet
        being ambiguous, and guessing between them would measure the wrong
        one.
        """
        number = (self.item_no or '').strip()
        if not number or self.boq_line_id.item_no == number:
            return
        billing = self.billing_id
        domain = [('item_no', '=', number), ('is_section', '=', False)]
        # On a form the certificate is a record that does not exist yet and
        # its x2many values arrive as copies, so the bills are read through
        # their origins -- the same reading ``_onchange_boq_ids`` does.
        bills = billing.boq_ids._origin
        if bills:
            domain.append(('boq_id', 'in', bills.ids))
        elif billing.project_id:
            domain.append(('boq_id.project_id', '=', billing.project_id.id))
        matches = self.env['construction.boq.line'].search(domain, limit=2)
        if len(matches) == 1:
            self.boq_line_id = matches
            # The same filling as picking it from the list: description,
            # unit, contract quantity, rate and what came before.
            self._onchange_boq_line_id()
            return
        where = ', '.join(bills.mapped('display_name')) or (
            billing.project_id.display_name or '')
        if not matches:
            message = self.env._(
                'No item numbered "%(number)s" on %(where)s. Check the '
                'number, or pick the item from the list.',
                number=number, where=where)
        else:
            message = self.env._(
                'More than one item on %(where)s is numbered "%(number)s", '
                'so pick the one meant from the list.',
                number=number, where=where)
        return {'warning': {
            'title': self.env._('Item not found'), 'message': message}}

    def _approved_certificate_message(self):
        return self.env._(
            'This certificate is approved and counted against the contract, '
            'so it can no longer be edited. Cancel it and reset it to draft '
            'to change it:')

    def write(self, vals):
        if typed_fields(self, vals):
            frozen = self.filtered(
                lambda line: line.billing_id.state in CONFIRMED_STATES)
            if frozen:
                refuse(frozen.billing_id, self._approved_certificate_message())
        # Only when the item moves and the bill is not being set with
        # it: a bill cleared on purpose stays cleared.
        if vals.get('boq_line_id') and 'boq_id' not in vals:
            vals = self._fill_bill_from_item(vals)
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        billings = self.env['construction.ra.billing'].browse([
            vals['billing_id'] for vals in vals_list if vals.get('billing_id')])
        frozen = billings.filtered(
            lambda billing: billing.state in CONFIRMED_STATES)
        if frozen:
            refuse(frozen, self._approved_certificate_message())
        return super().create([
            self._fill_bill_from_item(vals) for vals in vals_list])

    def unlink(self):
        frozen = self.billing_id.filtered(
            lambda billing: billing.state in CONFIRMED_STATES)
        if frozen:
            refuse(frozen, self._approved_certificate_message())
        return super().unlink()
