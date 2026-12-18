import type { BaseLayoutProps } from 'fumadocs-ui/layouts/shared';
import { navigationLabel } from './navigation-data';
import { localizedHref, MARKETPLACE_URL, publicHref, type Locale } from './urls';

export function layoutOptions(locale: Locale): BaseLayoutProps {
  return {
    nav: {
      url: localizedHref('/', locale),
      title: <><img src={publicHref('/img/logo.png')} alt="" width={28} height={28} className="dark:hidden" /><img src={publicHref('/img/logo-dark.png')} alt="" width={28} height={28} className="hidden dark:block" /><span>Hermes Agent · geeknik</span></>,
    },
    githubUrl: 'https://github.com/geeknik/hermes-agent',
    links: [
      { text: navigationLabel('Docs', locale), url: localizedHref('/', locale) },
      { text: navigationLabel('Skills', locale), url: MARKETPLACE_URL.skills, external: true },
      { text: navigationLabel('Plugins', locale), url: MARKETPLACE_URL.plugins, external: true },
      { text: locale === 'zh-Hans' ? '安装此分支' : 'Install this fork', url: 'https://github.com/geeknik/hermes-agent#install-this-fork', external: true },
      { text: locale === 'zh-Hans' ? '问题' : 'Issues', url: 'https://github.com/geeknik/hermes-agent/issues', external: true },
    ],
    themeSwitch: { enabled: true },
  };
}
