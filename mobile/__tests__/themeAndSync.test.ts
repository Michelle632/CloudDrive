import fs from 'fs';
import path from 'path';
import {
  listMobileThemes,
  listThemeFamilies,
  resolveMobileTheme,
  resolveThemeByFamilyAndMode,
  THEME_REGISTRY,
} from '../src/theme/registry';

describe('Mobile ThemeRegistry', () => {
  it('stays byte-synced with shared src/themes/registry.json', () => {
    const mobilePath = path.resolve(__dirname, '..', 'src', 'theme', 'registry.json');
    const sharedPath = path.resolve(__dirname, '..', '..', 'src', 'themes', 'registry.json');
    expect(fs.readFileSync(mobilePath, 'utf8')).toBe(fs.readFileSync(sharedPath, 'utf8'));
  });

  it('includes Graphite Mono (L/D), Signal Ember (L/D), Pure Black, and Pure White with zero trademark leakage', () => {
    const ids = listMobileThemes().map((t) => t.id);
    expect(ids).toEqual(
      expect.arrayContaining([
        'GraphiteMonoLight',
        'GraphiteMonoDark',
        'SignalEmberLight',
        'SignalEmberDark',
        'AzureBlueLight',
        'AzureBlueDark',
        'PureBlack',
        'PureWhite',
      ])
    );
    expect(JSON.stringify(THEME_REGISTRY).toLowerCase()).not.toContain('b' + 'rex');
  });

  it('resolves System polarity to Graphite Mono L/D and defaults unknown IDs to GraphiteMonoDark', () => {
    expect(resolveMobileTheme('System', 'light').id).toBe('GraphiteMonoLight');
    expect(resolveMobileTheme('System', 'dark').id).toBe('GraphiteMonoDark');
    expect(resolveMobileTheme('NonExistentTheme').id).toBe('GraphiteMonoDark');
    expect(resolveMobileTheme('signal-ember-light').colors.primary).toBe('#FF3D00');
    expect(resolveMobileTheme('azure-blue-light').colors.primary).toBe('#3B82F6');
    expect(resolveMobileTheme('azure-blue-dark').colors.card).toBe('#262626');
  });

  it('groups themes by family name with independent light/dark/system polarity toggle', () => {
    const names = listThemeFamilies().map((f) => f.familyName);
    expect(names).toEqual(expect.arrayContaining(['Graphite Mono', 'Signal Ember', 'Azure Blue', 'Pure']));
    expect(resolveThemeByFamilyAndMode('graphite-mono', 'light').id).toBe('GraphiteMonoLight');
    expect(resolveThemeByFamilyAndMode('graphite-mono', 'dark').id).toBe('GraphiteMonoDark');
    expect(resolveThemeByFamilyAndMode('signal-ember', 'light').id).toBe('SignalEmberLight');
    expect(resolveThemeByFamilyAndMode('signal-ember', 'dark').id).toBe('SignalEmberDark');
    expect(resolveThemeByFamilyAndMode('azure-blue', 'light').id).toBe('AzureBlueLight');
    expect(resolveThemeByFamilyAndMode('azure-blue', 'dark').id).toBe('AzureBlueDark');
    expect(resolveThemeByFamilyAndMode('pure-mono', 'light').id).toBe('PureWhite');
    expect(resolveThemeByFamilyAndMode('pure-mono', 'dark').id).toBe('PureBlack');
  });
});
