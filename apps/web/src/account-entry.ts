// Use the existing authenticated account and payment UI in a separate document.
if (!location.hash || location.hash === '#' || location.hash === '#/') {
  history.replaceState(null, '', `${location.pathname}${location.search}#/account`);
}
void import('./main');
