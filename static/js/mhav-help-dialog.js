
(() => {
  const dialog = document.getElementById('mhav-course-admin-help');
  if (!dialog || typeof dialog.showModal !== 'function') return;
  const openButton = document.querySelector('[data-help-open]');
  const closeButtons = dialog.querySelectorAll('[data-help-close]');
  const tocLinks = dialog.querySelectorAll('.mhav-help-toc a');
  openButton?.addEventListener('click', () => dialog.showModal());
  closeButtons.forEach((button) => button.addEventListener('click', () => dialog.close()));
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog) dialog.close();
  });
  tocLinks.forEach((link) => {
    link.addEventListener('click', (event) => {
      const target = dialog.querySelector(link.getAttribute('href'));
      if (!target) return;
      event.preventDefault();
      target.scrollIntoView({behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth', block: 'start'});
    });
  });
})();
