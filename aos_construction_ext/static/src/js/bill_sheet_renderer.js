/** @odoo-module **/

/**
 * A certificate sheet that reads bill by bill.
 *
 * A certificate measured against several bills carries a heading row
 * above each bill's items and a total row under them. Those rows name a
 * bill; they do not measure anything, so the columns that identify an
 * item -- its number, the bill item behind it, its description -- have
 * nothing to put in three separate cells and the name ends up stranded
 * in the third of them, with two empty boxes in front of it.
 *
 * This merges those columns into one cell on those rows, and only on
 * those rows. Everything to the right of the description is left
 * exactly where it is, which is the point: a bill's total has to sit
 * directly under the column it totals, and a merge that swallowed the
 * whole row would push it anywhere.
 *
 * The technique is Odoo's own -- `getColumns` is asked per record, and a
 * column may carry a colspan -- taken from the section renderer the
 * accounting module uses on an invoice. That one cannot be reused here:
 * it is written around a field called `name`, and a certificate line
 * has no such field. Its description is `boq_line_description`.
 */

import { toRaw } from "@odoo/owl";
import { ListRenderer } from "@web/views/list/list_renderer";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";
import { registry } from "@web/core/registry";

/** The column a heading or a total writes its name into. */
const TITLE_FIELD = "boq_line_description";

export class BillSheetRenderer extends ListRenderer {
    getColumns(record) {
        const columns = super.getColumns(record);
        if (!record.data.display_type) {
            return columns;
        }
        return this.getBillRowColumns(columns);
    }

    /**
     * The footer totals the items, and only the items.
     *
     * A footer sums every row the list can see. On a sheet that carries
     * a total row per bill, that counts each bill twice: once in its
     * items and again in the total underneath them. The money columns
     * were left without a footer for that reason, which answered the
     * wrong question -- the sheet still wants a figure at the bottom,
     * it just must not double-count the rows that are themselves
     * figures.
     *
     * So the headings and totals are taken out of view for the length
     * of the calculation and Odoo's own aggregation runs over what is
     * left. Swapped on the raw list rather than the reactive one: a
     * write to the reactive object during a render schedules another
     * render, and this runs during one.
     */
    computeAggregates() {
        const list = this.props.list;
        const everything = list.records;
        const items = everything.filter((record) => !record.data.display_type);
        if (items.length === everything.length) {
            return super.computeAggregates();
        }
        const raw = toRaw(list);
        raw.records = items;
        try {
            return super.computeAggregates();
        } finally {
            raw.records = everything;
        }
    }

    /**
     * The identifying columns and the description, as one cell.
     *
     * The handle keeps its own cell so a row can still be dragged, and
     * every column after the description is returned untouched so the
     * figures stay under their headers.
     */
    getBillRowColumns(columns) {
        const titleIndex = columns.findIndex((col) => col.name === TITLE_FIELD);
        if (titleIndex < 0) {
            // The description is not on the sheet at all: nothing to
            // merge into, and a merge into a missing cell would drop the
            // name entirely.
            return columns;
        }
        const handles = columns.filter((col) => col.widget === "handle");
        const merged = columns.slice(handles.length, titleIndex + 1);
        if (merged.length < 2) {
            return columns;
        }
        return [
            ...handles,
            { ...columns[titleIndex], colspan: merged.length },
            ...columns.slice(titleIndex + 1),
        ];
    }
}

export class BillSheetX2Many extends X2ManyField {
    static components = { ...X2ManyField.components, ListRenderer: BillSheetRenderer };
}

export const billSheetX2Many = {
    ...x2ManyField,
    component: BillSheetX2Many,
};

registry.category("fields").add("bill_sheet_one2many", billSheetX2Many);
