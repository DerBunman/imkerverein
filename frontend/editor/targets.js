const CLUB_LINK_TARGET = new RegExp(
  '^(equipment:catalog|action:account|' +
  'page:(home|about|history|goals|board|join|contact|downloads|imprint|privacy|page-[a-z0-9](?:[a-z0-9-]{0,25}[a-z0-9])?)|' +
  'news:news-[0-9a-f]{24}|' +
  'campaign:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|' +
  'event:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$',
);

export const validClubLinkTarget = target => typeof target === 'string' && CLUB_LINK_TARGET.test(target);
