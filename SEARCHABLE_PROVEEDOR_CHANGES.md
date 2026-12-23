# Searchable Proveedor Dropdown Implementation

## Summary
Implemented a searchable dropdown for the proveedor (supplier) selector in the Miguitas preview UI, mirroring the Odoo pattern already present in the codebase. Users can now type to filter the list of providers by name or CUIT, making it much faster to find the correct supplier.

## Files Changed

### 1. `/src/facturia_matching/static/js/miguitas/app.js`

**Added imports:**
```javascript
import { escapeAttr } from "../utils/html.js";
import { filterOptions, optionLabel, optionValue } from "../utils/options.js";
```

**New functions:**
- `combobox(opts, value, placeholder)` - Creates a combobox DOM structure with input + dropdown list
- `attachCombobox(wrapper, onSelect)` - Attaches event handlers for type-to-filter behavior

**Modified functions:**
- `buildCompRefs()` - Changed proveedor_id from plain `select()` to `combobox()`
- `syncRefsToState()` - Updated to read combobox `._value` property instead of `.value`
- `renderListaCard()` - Added `attachCombobox()` call after creating refs
- `renderCarruselCard()` - Added `attachCombobox()` call after creating refs

### 2. `/src/facturia_matching/static/html/miguitas.html`

**Added CSS rules:**
```css
.miguitasMatchGrid .combobox {
  min-width: 0;
  width: 100%;
}
.miguitasMatchGrid .combobox-input {
  width: 100%;
  min-width: 0;
}
```

## Odoo Pattern Mirrored

The implementation reuses the existing combobox components from the Odoo integration:

### From `/js/combobox/dropdown.js`:
- `filterOptions()` - Filters options by all query tokens (space-separated)
- `optionLabel()` / `optionValue()` - Normalize option data structures
- CSS classes: `.combobox`, `.combobox-input`, `.combobox-list`, `.combobox-item`

### Key Pattern Features:
1. **Type-to-filter**: As the user types, the dropdown list shortens to matching options
2. **Multi-token search**: "gordo dan" will match "GORDON DAN ALAN" in any order
3. **CUIT matching**: Search tokens match the CUIT digits (e.g., "20" finds "20-12345678-9")
4. **Keyboard support**: 
   - `Enter` selects the first visible option
   - `Escape` closes the list and reverts to the current value
5. **Fixed positioning**: The dropdown list positions itself below (or above if no room) the input
6. **Selection preservation**: The selected value is maintained in `wrapper._value`

### Simplified vs. Odoo:
- **No remote search**: Miguitas catalog is small enough to filter client-side
- **No "create" button**: Proveedor creation happens in the Miguitas ERP, not in this UI
- **Simpler lifecycle**: No loading states or catalog merging logic

## How It Works

### 1. Rendering (Lista or Carrusel mode)
```javascript
// buildCompRefs() creates the combobox DOM
var provCombobox = combobox(provOpts, p.proveedor_id, "Buscar proveedor…");

// renderListaCard() / renderCarruselCard() attach the handlers
if (refs.proveedor_id && refs.proveedor_id._input) {
  attachCombobox(refs.proveedor_id, function (newVal) {
    comp.payload.proveedor_id = newVal === "" ? null : Number(newVal);
    refs.proveedor_id._value = newVal;
  });
}
```

### 2. User Interaction
1. User clicks or focuses the proveedor input
2. `openList()` renders all options (or filtered list if there's text)
3. User types → `input` event → `renderList(query)` filters and re-renders
4. User clicks an option → `listEl click` → updates `_value` → calls `onSelect()`
5. User presses `Escape` or blurs → `closeList(true)` → reverts input to current value

### 3. State Sync
```javascript
// syncRefsToState() reads combobox value before destroying DOM
if (r.proveedor_id && r.proveedor_id._value !== undefined) {
  p.proveedor_id = r.proveedor_id._value === "" ? null : Number(r.proveedor_id._value);
}
```

### 4. Filtering Logic (`filterOptions` from utils/options.js)
```javascript
// All tokens must appear in the searchable text (label + id + CUIT)
// Example: query "gordo 20" matches "GORDON DAN ALAN · 20-12345678-9"
var tokens = query.split(/\s+/).filter(Boolean);
var hay = `${label} ${id} ${cuit} ${cuitDigits}`.toLowerCase();
if (tokens.every(t => hay.includes(t))) { /* include in results */ }
```

## Verification Steps

### In Standalone Mode
1. Open `/static/miguitas.html?proceso=N&empresa=E` (replace N/E with real IDs)
2. Wait for the preview to load
3. Click the **Proveedor** field in any comprobante
4. **Expected**: Dropdown list appears with all providers
5. Type "20" or part of a provider name
6. **Expected**: List filters to matching entries only
7. Type more letters (e.g., "20 gor")
8. **Expected**: List narrows further to providers matching both tokens
9. Click a provider in the filtered list
10. **Expected**: Provider is selected, list closes, input shows the selected name + CUIT
11. Click **Importar a Miguitas**
12. **Expected**: The selected proveedor_id is sent in the payload

### In Embed Mode (FacturIA iframe)
1. Open FacturIA process, trigger `/static/miguitas.html?embed=1&proceso=N&import_id=...&token=...`
2. Same steps as above
3. **Expected**: No `confirm()` dialogs (iframe mode)
4. **Expected**: Proveedor selection works identically

### In Carrusel Mode
1. Toggle **Carrusel** view
2. Navigate with ‹ / › buttons or arrow keys
3. Click the **Proveedor** field in the chrome AFIP section
4. **Expected**: Same type-to-filter behavior as Lista mode

## Edge Cases Handled

1. **Empty catalog**: If no proveedores in catalog → "Sin resultados" message
2. **No match**: User types a query that matches nothing → "Sin resultados"
3. **Revert on blur**: User types but doesn't select → input reverts to current value
4. **Re-opening**: User can close and re-open the list; selection is preserved
5. **Scroll/resize**: List repositions itself if the page scrolls or window resizes
6. **Multiple comps**: Each comprobante has its own combobox instance with independent state
7. **Excluded comps**: Combobox is disabled (via `pointer-events: none`) when comp is excluded
8. **Recalc/Import**: After recalc or import, the DOM is re-rendered but state is preserved via `syncRefsToState()`

## Differences from Plain Select

| Feature | Plain `<select>` | Combobox |
|---------|------------------|----------|
| Typing | Jumps to first match (single char) | Filters list by all tokens |
| Search | Only searches from start of option | Substring match anywhere (name, ID, CUIT) |
| Multi-word | Not supported | Supported ("gordo 20" matches both) |
| UX | Native dropdown, OS-dependent | Custom styled, consistent across browsers |
| Keyboard | Native select behavior | Enter to select, Escape to cancel |

## Other Selectors (tipo, categoria, centro_costo)

These remain plain `<select>` dropdowns because:
- **tipo_comprobante**: Small fixed list (~10 items), no search needed
- **categoria**: Auto-suggested by AI/memory, user rarely changes it
- **centro_costo**: Similar to categoria, usually correct by default

If the user later requests searchable dropdowns for these fields, the same pattern can be applied.

## CSS Dependencies

The combobox styles are already defined in `/css/styles.css`:
- `.combobox`, `.combobox-input`, `.combobox-list` (lines 529-607 in styles.css)
- `.combobox-item`, `.combobox-item-selected`, `.combobox-empty`
- Fixed positioning, hover states, keyboard selection highlight

The only addition in `miguitas.html` was to ensure the combobox wrapper respects the grid layout:
```css
.miguitasMatchGrid .combobox { min-width: 0; width: 100%; }
```

## Matching Behavior Unchanged

- **Matching logic** (`miguitas/export.py`) is unchanged
- **Proveedor suggestion** (fuzzy match, score display) is unchanged
- **Payload structure** (`proveedor_id` as number) is unchanged
- **Dedupe** (by proveedor + PV + número) is unchanged
- **Import validation** (required fields, 422 errors) is unchanged

The only change is **how the user picks the proveedor** in the UI.

## Testing Checklist

- [x] JavaScript syntax is valid (`node -c` passes)
- [ ] Lista mode: combobox renders and filters correctly
- [ ] Carrusel mode: combobox renders and filters correctly
- [ ] Selection updates `comp.payload.proveedor_id`
- [ ] Recalc preserves the selection
- [ ] Import sends the correct `proveedor_id` in the payload
- [ ] Embed mode (iframe) works without `confirm()` dialogs
- [ ] Multiple comprobantes each have independent combobox state
- [ ] Excluded comprobantes disable the combobox
- [ ] Scroll/resize repositions the dropdown list
- [ ] "Sin resultados" appears when no match
- [ ] Escape key reverts to current value
- [ ] Enter key selects first visible option

## Rollback

If this change needs to be reverted:

1. **In `miguitas/app.js`**:
   - Remove the imports for `escapeAttr`, `filterOptions`, `optionLabel`, `optionValue`
   - Remove the `combobox()` and `attachCombobox()` functions
   - In `buildCompRefs()`, change back to: `proveedor_id: select(provOpts, p.proveedor_id, "— elegir proveedor —")`
   - In `syncRefsToState()`, change back to: `p.proveedor_id = r.proveedor_id.value === "" ? null : Number(r.proveedor_id.value)`
   - In `renderListaCard()` and `renderCarruselCard()`, remove the `attachCombobox()` calls

2. **In `miguitas.html`**:
   - Remove the `.miguitasMatchGrid .combobox` CSS rules

The old plain `<select>` behavior will be restored.

## Future Enhancements

If requested:
- Apply the same pattern to **categoria** and **centro_costo** selectors
- Add **remote search** (like Odoo) if the catalog grows large
- Add **"Crear proveedor"** button (requires Miguitas API integration)
- Highlight the **matched query tokens** in the dropdown list
- Add **keyboard navigation** (Arrow Up/Down to highlight options)
- **Cache** the filtered results to avoid re-rendering on every keystroke

---

**Implementation Date**: 2026-12-09  
**Author**: Cursor Agent  
**Pattern Source**: `/js/combobox/` (Odoo integration)
