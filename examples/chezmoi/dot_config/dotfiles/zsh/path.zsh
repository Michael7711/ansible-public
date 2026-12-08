# Keep the first occurrence of each directory in the array tied to PATH.
typeset -U path

if [[ $OSTYPE == darwin* ]]; then
  case $CPUTYPE in
    arm64|aarch64) _dotfiles_brew_prefix=/opt/homebrew ;;
    *)            _dotfiles_brew_prefix=/usr/local ;;
  esac
  if [[ -x "$_dotfiles_brew_prefix/bin/brew" ]]; then
    path=("$_dotfiles_brew_prefix/bin" "$_dotfiles_brew_prefix/sbin" "${path[@]}")
  fi
  unset _dotfiles_brew_prefix
fi

if [[ -d "$HOME/.local/bin" ]]; then
  path=("$HOME/.local/bin" "${path[@]}")
fi
export PATH
