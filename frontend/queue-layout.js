// Keep expanded and empty rows aligned with the columns CSS actually shows.
export function syncQueueColspan() {
  const table = document.querySelector('#tabel-antrean .conveyor-table');
  const extraColumn = table?.querySelector('thead .conveyor-wide');
  if (!extraColumn) return;
  const span = getComputedStyle(extraColumn).display === 'none' ? 4 : 7;
  for (const cell of table.querySelectorAll('[data-conveyor-span]')) cell.colSpan = span;
}

export function observeQueueLayout() {
  const queue = document.querySelector('.antrean-workspace');
  if (!queue) return;
  syncQueueColspan();
  new ResizeObserver(syncQueueColspan).observe(queue);
}
