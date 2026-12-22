(function () {
    const MIN_COLUMN_WIDTH = 70;
    const MAX_INITIAL_COLUMN_WIDTH = 200;

    function storageKey(table, columnCount) {
        const tableId = table.id || table.dataset.resizableKey || window.location.pathname;
        return "resizable-table:" + tableId + ":" + columnCount;
    }

    function readWidths(key) {
        try {
            const widths = JSON.parse(localStorage.getItem(key) || "[]");
            return Array.isArray(widths) ? widths : [];
        } catch (error) {
            return [];
        }
    }

    function addResizeHint(table) {
        if (table.dataset.resizableHint === "false") return;

        const tableContainer = table.closest(".table-responsive") || table.parentElement;
        if (!tableContainer || tableContainer.previousElementSibling?.classList.contains("resizable-table-hint")) {
            return;
        }

        const hint = document.createElement("div");
        hint.className = "resizable-table-hint";
        hint.innerHTML = '<span class="resizable-table-hint__icon" aria-hidden="true">↔</span><span>Ширину колонок можна змінювати: наведіть курсор на межу між назвами колонок і потягніть її вліво або вправо.</span>';
        tableContainer.parentElement.insertBefore(hint, tableContainer);
    }

    function leafHeaders(table) {
        const rows = Array.from(table.querySelectorAll(":scope > thead > tr"));
        const grid = [];
        rows.forEach(function (row, rowIndex) {
            grid[rowIndex] = grid[rowIndex] || [];
            let columnIndex = 0;
            Array.from(row.children).forEach(function (cell) {
                while (grid[rowIndex][columnIndex]) {
                    columnIndex += 1;
                }
                const colspan = Number(cell.getAttribute("colspan")) || 1;
                const rowspan = Number(cell.getAttribute("rowspan")) || 1;
                for (let rowOffset = 0; rowOffset < rowspan; rowOffset += 1) {
                    const targetRow = rowIndex + rowOffset;
                    grid[targetRow] = grid[targetRow] || [];
                    for (let columnOffset = 0; columnOffset < colspan; columnOffset += 1) {
                        grid[targetRow][columnIndex + columnOffset] = cell;
                    }
                }
                columnIndex += colspan;
            });
        });
        return (grid[grid.length - 1] || []).filter(Boolean);
    }

    function initializeTable(table) {
        if (table.dataset.resizableReady === "true") return;

        const headers = leafHeaders(table);
        if (!headers.length) return;

        table.dataset.resizableReady = "true";
        table.classList.add("resizable-table");
        addResizeHint(table);

        const key = storageKey(table, headers.length);
        const savedWidths = readWidths(key);
        const colgroup = document.createElement("colgroup");
        const columns = headers.map(function (header, index) {
            const column = document.createElement("col");
            const savedWidth = Number(savedWidths[index]);
            const minimumWidth = Number(header.dataset.minWidth) || MIN_COLUMN_WIDTH;
            const measuredWidth = Math.min(
                MAX_INITIAL_COLUMN_WIDTH,
                Math.ceil(header.getBoundingClientRect().width)
            );
            const initialWidth = Math.max(minimumWidth, savedWidth || measuredWidth);
            column.dataset.minWidth = minimumWidth;
            column.style.width = initialWidth + "px";
            colgroup.appendChild(column);
            return column;
        });
        table.insertBefore(colgroup, table.firstChild);

        function applyTableWidth() {
            const totalWidth = columns.reduce(function (total, column) {
                return total + parseFloat(column.style.width);
            }, 0);
            table.style.width = Math.round(totalWidth) + "px";
        }

        function saveWidths() {
            localStorage.setItem(
                key,
                JSON.stringify(columns.map(function (column) {
                    return Math.round(parseFloat(column.style.width));
                }))
            );
        }

        applyTableWidth();

        headers.forEach(function (header, index) {
            const resizer = document.createElement("span");
            resizer.className = "table-column-resizer";
            resizer.title = "Потягніть межу, щоб змінити ширину колонки";
            resizer.setAttribute("aria-hidden", "true");
            header.appendChild(resizer);

            resizer.addEventListener("pointerdown", function (event) {
                if (event.button !== 0) return;
                event.preventDefault();
                event.stopPropagation();

                const startX = event.clientX;
                const startWidth = parseFloat(columns[index].style.width);
                document.body.classList.add("is-resizing-table-column");
                resizer.classList.add("is-resizing");

                function resize(moveEvent) {
                    const minimumWidth = Number(columns[index].dataset.minWidth) || MIN_COLUMN_WIDTH;
                    const newWidth = Math.max(
                        minimumWidth,
                        startWidth + moveEvent.clientX - startX
                    );
                    columns[index].style.width = Math.round(newWidth) + "px";
                    applyTableWidth();
                }

                function stop() {
                    document.body.classList.remove("is-resizing-table-column");
                    resizer.classList.remove("is-resizing");
                    document.removeEventListener("pointermove", resize);
                    document.removeEventListener("pointerup", stop);
                    document.removeEventListener("pointercancel", stop);
                    saveWidths();
                }

                document.addEventListener("pointermove", resize);
                document.addEventListener("pointerup", stop);
                document.addEventListener("pointercancel", stop);
            });
        });
    }

    function initializeResizableTables(root) {
        root.querySelectorAll("table[data-resizable-columns]").forEach(initializeTable);
    }

    document.addEventListener("DOMContentLoaded", function () {
        initializeResizableTables(document);
    });
})();
