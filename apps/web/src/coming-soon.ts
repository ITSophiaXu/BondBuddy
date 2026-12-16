export function comingSoonFeature(hash: string): string | null {
  const route = hash.replace(/^#/, '').replace(/^\//, '');
  if (/^review(?:[/?]|$)/.test(route) || /^projects\/[^/?]+\/review(?:[/?]|$)/.test(route)) return '复核募集书';
  if (/^(?:generate|generation)(?:[/?]|$)/.test(route)) return '文件生成';
  if (/^consistency(?:[/?]|$)/.test(route)) return '文件一致性检查';
  return null;
}
export function showComingSoon(feature: string): void {
  let dialog = document.querySelector<HTMLDialogElement>('#feature-coming-soon');
  if (!dialog) {
    dialog = document.createElement('dialog');
    dialog.id = 'feature-coming-soon';
    dialog.className = 'feature-coming-soon';
    dialog.setAttribute('aria-labelledby', 'feature-coming-soon-heading');
    dialog.setAttribute('aria-describedby', 'feature-coming-soon-description');
    const heading = document.createElement('h2'); heading.id = 'feature-coming-soon-heading'; heading.textContent = '即将上线';
    const description = document.createElement('p'); description.id = 'feature-coming-soon-description';
    const close = document.createElement('button'); close.dataset.telemetryId = "coming-soon.runtime-001"; close.type = 'button'; close.className = 'btn primary'; close.textContent = '知道了';
    close.addEventListener('click', () => dialog!.close());
    dialog.append(heading, description, close); document.body.append(dialog);
  }
  dialog.querySelector('p')!.textContent = `${feature}功能即将上线，敬请期待。`;
  if (!dialog.open) dialog.showModal();
}
export function blockUpcomingBusiness(business: string): boolean {
  if (!['review', 'generation'].includes(business)) return false;
  showComingSoon(business === 'review' ? '复核募集书' : '文件生成');
  return true;
}
/** Capture before workspace click handlers: clicking a placeholder must not navigate or submit work. */
export function installComingSoon(): void {
  document.addEventListener('click', event => {
    const element = event.target instanceof Element ? event.target.closest<HTMLElement>('a[href], [data-coming-soon]') : null;
    if (!element) return;
    const feature = element.dataset.comingSoon || (element instanceof HTMLAnchorElement ? comingSoonFeature(new URL(element.href, location.href).hash) : null);
    if (!feature) return;
    event.preventDefault(); event.stopImmediatePropagation(); showComingSoon(feature);
  }, true);
}
