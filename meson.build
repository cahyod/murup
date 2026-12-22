project(
  'murup',
  version: '0.1.0',
  meson_version: '>= 0.63.0',
  default_options: ['warning_level=1'],
)

python = import('python')
py = python.find_installation('/usr/bin/python3')

py.install_sources(
  'murup/__init__.py',
  'murup/__main__.py',
  'murup/application.py',
  'murup/cli.py',
  'murup/device_manager.py',
  'murup/iso_inspector.py',
  'murup/persistence.py',
  'murup/privileged.py',
  'murup/window.py',
  'murup/writer.py',
  subdir: 'murup',
)

install_data(
  'bin/murup',
  install_dir: get_option('bindir'),
  install_mode: 'rwxr-xr-x',
)

install_data(
  'bin/murup-privileged',
  install_dir: get_option('libexecdir'),
  install_mode: 'rwxr-xr-x',
)

install_data(
  'data/org.murup.Murup.desktop',
  install_dir: get_option('datadir') / 'applications',
)

install_data(
  'data/org.murup.Murup.policy',
  install_dir: get_option('datadir') / 'polkit-1' / 'actions',
)

install_data(
  'data/icons/org.murup.Murup.svg',
  install_dir: get_option('datadir') / 'icons' / 'hicolor' / 'scalable' / 'apps',
)

# Catatan: butuh python3-gi, gir1.2-gtk-4.0, gir1.2-adw-1, parted,
# dosfstools, ntfs-3g, p7zip-full, gdisk, e2fsprogs, grub2-common,
# grub-efi-amd64-bin, syslinux, extlinux.
