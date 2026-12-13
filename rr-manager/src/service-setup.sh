PYTHON_DIR="/var/packages/python311/target/bin"
PACKAGE="rr-manager"
PATH="${SYNOPKG_PKGDEST}/env/bin:${SYNOPKG_PKGDEST}/bin:${SYNOPKG_PKGDEST}/usr/bin:${PYTHON_DIR}:${PATH}"
CFG_FILE="${SYNOPKG_PKGDEST}/app/config.txt"

# config.txt is not shipped read-only: it is filled in at install time. The CGI
# scripts read it synchronously on every page load, so any install path that
# leaves it empty (upgrade without a saved copy, unexpanded template) breaks the
# whole DSM page instead of degrading one field. Rebuild it whenever it is
# missing, empty or still carries the @this_is_* placeholders.
ensure_config ()
{
    if [ -s "${CFG_FILE}" ] && ! grep -q "@this_is_" "${CFG_FILE}"; then
        return 0
    fi

    local share_path="${wizard_download_dir}"
    local share_name="${wizard_download_share}"
    local var_file="${SYNOPKG_PKGDEST}/../etc/installer-variables"

    if [ -f "${var_file}" ]; then
        # shellcheck disable=SC1090
        . "${var_file}"
        share_path="${share_path:-${SHARE_PATH}}"
        share_name="${share_name:-${SHARE_NAME}}"
    fi

    share_path="${share_path:-/volume1/rr/}"
    share_name="${share_name:-rr}"
    case "${share_path}" in
    */) ;;
    *) share_path="${share_path}/" ;;
    esac

    echo "Rebuild ${CFG_FILE} for share ${share_name} at ${share_path}"
    cat >"${CFG_FILE}" <<CFGEOF
UPLOAD_DIR_PATH=${share_path}
SHARE_NAME=${share_name}
RR_TMP_DIR=tmp
RR_UPDATE_PROGRESS_FILE=rr_update_progress
CFGEOF
    mkdir -p "${share_path}tmp"
    chown sc-rr-manager:synocommunity "${CFG_FILE}" 2>/dev/null || true
    chown sc-rr-manager:synocommunity "${share_path}tmp" 2>/dev/null || true
    chmod 644 "${CFG_FILE}"
    return 0
}

service_postinst ()
{
    separator="===================================================="

    echo ${separator}
    install_python_virtualenv

    echo ${separator}
    install_python_wheels

    echo ${separator}
    echo "Install packages to the app/libs folder"
    ${SYNOPKG_PKGDEST}/env/bin/pip install --target ${SYNOPKG_PKGDEST}/app/scripts/libs/ -r ${SYNOPKG_PKGDEST}/share/wheelhouse/requirements.txt

    echo ${separator}
     if [ "${SYNOPKG_PKG_STATUS}" == "INSTALL" ]; then
        echo "Populate config.txt"
        sed -i -e "s|@this_is_upload_realpath@|${wizard_download_dir}|g" \
            -e "s|@this_is_sharename@|${wizard_download_share}|g" \
        "${CFG_FILE}"
    fi
    ensure_config
}

service_preupgrade ()
{
 # Save configuration files
    rm -fr "${SYNOPKG_TEMP_UPGRADE_FOLDER}/${PACKAGE}"
    mkdir -p "${SYNOPKG_TEMP_UPGRADE_FOLDER}/${PACKAGE}"

      # Save package config
    if [ -f "${CFG_FILE}" ]; then
        mv "${CFG_FILE}" "${SYNOPKG_TEMP_UPGRADE_FOLDER}/${PACKAGE}/config.txt"
    fi
}

service_postupgrade ()
{
    local saved="${SYNOPKG_TEMP_UPGRADE_FOLDER}/${PACKAGE}/config.txt"

    # Only replace the installed file when the saved copy really made it
    # through the upgrade: an unconditional rm here is what leaves the package
    # without config.txt when the temp folder gets cleared mid-upgrade.
    if [ -f "${saved}" ]; then
        rm -f "${CFG_FILE}"
        mv "${saved}" "${CFG_FILE}"
    fi

    ensure_config
    touch /tmp/rr_manager_installed
    rm -fr "${SYNOPKG_TEMP_UPGRADE_FOLDER}/${PACKAGE}"
}

# Uninstall the package does not remove the tasks from the scheduler due to lack of permissions
service_postuninst ()
{
    echo "DELETE FROM task WHERE task_name='RunRrUpdate'" | sqlite3 /usr/syno/etc/esynoscheduler/esynoscheduler.db
    echo "DELETE FROM task WHERE task_name='ApplyRRConfig'" | sqlite3 /usr/syno/etc/esynoscheduler/esynoscheduler.db
    echo "DELETE FROM task WHERE task_name='SetRootPrivsToRrManager'" | sqlite3 /usr/syno/etc/esynoscheduler/esynoscheduler.db
}