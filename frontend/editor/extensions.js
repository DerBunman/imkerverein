import { Node, mergeAttributes } from '@tiptap/core';

const secureUrl = value => {
  try {
    const url = new URL(value);
    return url.protocol === 'https:' && !url.username && !url.password &&
      (!url.port || url.port === '443') && !/[\s\\]/u.test(value);
  } catch {
    return false;
  }
};

const ClubLink = Node.create({
  name: 'clubLink',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  marks: '',
  addAttributes() {
    return {
      target: { default: 'action:account' },
      label: { default: '' },
      button: { default: false },
    };
  },
  // Copy/paste preserves only bounded typed references; never trusts HTML URLs.
  parseHTML() {
    return [{ tag: 'span[data-club-link][data-club-target]', getAttrs: el => {
      const target = el.getAttribute('data-club-target') || '';
      const label = el.textContent || '';
      if (!/^(action:account|page:(home|about|history|goals|board|join|contact|downloads|internal-downloads|imprint|privacy|page-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?)|news:news-[0-9a-f]{24})$/.test(target) ||
          !label.trim() || label.length > 120) return false;
      return { target, label, button: el.getAttribute('data-club-button') === 'true' };
    } }];
  },
  renderHTML({ node }) {
    return ['span', mergeAttributes({ 'data-club-link': '', contenteditable: 'false',
      'data-club-target': node.attrs.target, 'data-club-button': String(node.attrs.button) }), node.attrs.label];
  },
});

const MediaImage = Node.create({
  name: 'mediaImage',
  group: 'block',
  atom: true,
  draggable: true,
  addOptions() { return { template: '' }; },
  addAttributes() { return { id: { default: '' }, alt: { default: '' }, caption: { default: '' } }; },
  parseHTML() {
    return [{ tag: 'figure[data-media-id]', getAttrs: el => {
      const id = el.getAttribute('data-media-id') || '';
      if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(id)) return false;
      const alt = el.querySelector('img')?.getAttribute('alt') || '';
      const caption = el.querySelector('figcaption')?.textContent || '';
      if (alt.length > 240 || caption.length > 240) return false;
      return { id, alt, caption };
    } }];
  },
  renderHTML({ node }) {
    const { id, alt, caption } = node.attrs;
    if (!/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(id)) return ['p', {}, 'Bild nicht verfügbar'];
    const src = this.options.template.replace('00000000-0000-0000-0000-000000000000', id);
    return ['figure', { 'data-media-id': id }, ['img', { src, alt }], ...(caption ? [['figcaption', {}, caption]] : [])];
  },
});

export { secureUrl, ClubLink, MediaImage };
