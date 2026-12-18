#!/bin/bash
# Read MARKETPLACE_MIGRATION_DB_PASSWORD_FILE into MARKETPLACE_MIGRATION_DB_PASSWORD.
# The bytes follow the Python loader: strict UTF-8, no interpolation, one optional
# terminal LF or CRLF, surrounding whitespace kept, and rejection of NUL, embedded
# line breaks, and empty or whitespace-only passwords. This file only defines
# functions. The provisioning script sources it.

_migration_password_fail() {
  printf '%s\n' "$1" >&2
  exit 1
}

_migration_password_strip_copy() {
  local value="$1"
  local mark
  local marks=(
    $'\t' $'\n' $'\v' $'\f' $'\r'
    $'\x1c' $'\x1d' $'\x1e' $'\x1f' ' '
    $'\xc2\x85' $'\xc2\xa0' $'\xe1\x9a\x80'
    $'\xe2\x80\x80' $'\xe2\x80\x81' $'\xe2\x80\x82' $'\xe2\x80\x83'
    $'\xe2\x80\x84' $'\xe2\x80\x85' $'\xe2\x80\x86' $'\xe2\x80\x87'
    $'\xe2\x80\x88' $'\xe2\x80\x89' $'\xe2\x80\x8a'
    $'\xe2\x80\xa8' $'\xe2\x80\xa9' $'\xe2\x80\xaf' $'\xe2\x81\x9f'
    $'\xe3\x80\x80'
  )
  _migration_password_stripped="$value"
  for mark in "${marks[@]}"; do
    _migration_password_stripped="${_migration_password_stripped//${mark}/}"
  done
}

_migration_password_is_blank() {
  _migration_password_strip_copy "$1"
  if [[ -z "${_migration_password_stripped}" ]]; then
    return 0
  fi
  return 1
}

_load_migration_password_file() {
  local path="$1"
  local content=""
  local status=0
  local errexit=0
  local mark
  local line_breaks=(
    $'\n' $'\r' $'\xe2\x80\xa8' $'\xe2\x80\xa9'
  )

  if _migration_password_is_blank "$path"; then
    unset _migration_password_stripped
    _migration_password_fail "migration password file path must not be empty"
  fi
  unset _migration_password_stripped
  if [[ ! -e "${path}" ]]; then
    _migration_password_fail "migration password file does not exist: ${path}"
  fi
  if [[ -d "${path}" || ! -f "${path}" ]]; then
    _migration_password_fail "migration password file is not a file: ${path}"
  fi
  if [[ ! -r "${path}" ]]; then
    _migration_password_fail "migration password file is not readable: ${path}"
  fi
  if ! iconv -f UTF-8 -t UTF-8 <"${path}" >/dev/null 2>/dev/null; then
    _migration_password_fail "migration password file is not valid UTF-8: ${path}"
  fi

  case $- in
    *e*) errexit=1 ;;
  esac
  set +e
  IFS= read -r -d '' content <"${path}"
  status=$?
  if [[ "${errexit}" -eq 1 ]]; then
    set -e
  fi
  if [[ "${status}" -eq 0 ]]; then
    unset content
    _migration_password_fail "migration password must not contain a NUL character"
  fi
  if [[ "${status}" -gt 1 ]]; then
    unset content
    _migration_password_fail "migration password file is not readable: ${path}"
  fi

  if [[ "${content}" == *$'\r\n' ]]; then
    content="${content%$'\r\n'}"
  elif [[ "${content}" == *$'\n' ]]; then
    content="${content%$'\n'}"
  fi
  for mark in "${line_breaks[@]}"; do
    if [[ "${content}" == *"${mark}"* ]]; then
      unset content
      _migration_password_fail "migration password file must contain a single line"
    fi
  done
  if _migration_password_is_blank "$content"; then
    unset _migration_password_stripped
    unset content
    _migration_password_fail "migration password must not be empty or whitespace-only"
  fi
  unset _migration_password_stripped

  MARKETPLACE_MIGRATION_DB_PASSWORD="${content}"
  unset content
}

resolve_migration_password_source() {
  local password_set=0
  local file_set=0
  if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD+x}" == "x" ]]; then
    password_set=1
  fi
  if [[ "${MARKETPLACE_MIGRATION_DB_PASSWORD_FILE+x}" == "x" ]]; then
    file_set=1
  fi
  if [[ "${password_set}" -eq 1 && "${file_set}" -eq 1 ]]; then
    _migration_password_fail \
      "set only one of MARKETPLACE_MIGRATION_DB_PASSWORD and MARKETPLACE_MIGRATION_DB_PASSWORD_FILE"
  fi
  if [[ "${file_set}" -eq 1 ]]; then
    _load_migration_password_file "${MARKETPLACE_MIGRATION_DB_PASSWORD_FILE}"
    unset MARKETPLACE_MIGRATION_DB_PASSWORD_FILE
  fi
}
