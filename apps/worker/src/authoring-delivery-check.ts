/** Host check of the direct-update delivery note. The note is model-written data:
 * the check only verifies that the two required sections exist, never their truth. */
export const DELIVERY_REQUIRED_SECTIONS = ['一轮自查', '待人工确认'] as const;
export type DeliveryCheck = { status: 'complete' | 'missing' | 'incomplete'; missing_sections: string[] };

// Older direct notes used “签发前须核实” for the same unresolved-items section.
const headingPatterns: Record<string, string> = { '一轮自查': '自查', '待人工确认': '(?:待人工确认|签发前须核实)' };
const heading = (name: string) => new RegExp(`^#{1,6}[ \\t]*[^\\r\\n]*${headingPatterns[name] ?? name}`, 'm');

export function checkDeliveryNote(text: string | null | undefined): DeliveryCheck {
  if (typeof text !== 'string' || !text.trim()) return { status: 'missing', missing_sections: [...DELIVERY_REQUIRED_SECTIONS] };
  const missing = DELIVERY_REQUIRED_SECTIONS.filter(name => !heading(name).test(text));
  return { status: missing.length ? 'incomplete' : 'complete', missing_sections: missing };
}

/** User-visible host notice when the model did not leave a complete delivery note. */
export function deliveryNoteNotice(check: DeliveryCheck): string | null {
  if (check.status === 'complete') return null;
  return check.status === 'missing'
    ? '宿主检查：模型未提交交付说明（一轮自查／待人工确认）。修订稿已生成，但本期缺项、未核实事项及未执行的检查未经模型列明，请人工全文核对。'
    : `宿主检查：交付说明缺少“${check.missing_sections.join('”“')}”小节，未列明的缺项和未核实事项请人工全文核对。`;
}
