SHELL := /bin/bash
outdir ?= $(CURDIR)
spec ?= vortex.spec

.PHONY: srpm
srpm:
	@set -euo pipefail; \
	spec_file="$(or $(spec),vortex.spec)"; \
	if [[ -d "$$spec_file" ]]; then spec_file="$$spec_file/vortex.spec"; fi; \
	spec_file=$$(realpath -e "$$spec_file"); \
	dir=$$(dirname "$$spec_file"); \
	mkdir -p "$(outdir)"; \
	output=$$(realpath "$(outdir)"); \
	if ! rpm -q rpm-build python3-pyyaml tar gzip >/dev/null || ! command -v curl >/dev/null; then \
	    dnf -y install rpm-build python3-pyyaml tar gzip /usr/bin/curl; \
	fi; \
	work=$$(mktemp -d); \
	trap 'rm -rf "$$work"' EXIT; \
	cd "$$work"; \
	cp "$$dir"/.copr/{extras.json,sources.sha256} "$$dir"/{vortex.1,vortex-fedora-startup.patch,check-linux.cjs,offline.py,build-offline.sh,pack-linux.cjs,package-cleanup.py,vortex.desktop,vortex-launcher,vortex-windows-dotnet,com.nexusmods.vortex.metainfo.xml,README.md} .; \
	rpmspec -P "$$spec_file" > expanded.spec; \
	grep -E '^Source[01]:' expanded.spec | while read -r key url; do \
	    curl -fsSL --proto '=https' --retry 4 -o "$${url##*#/}" "$${url%%#*}"; \
	done; \
	sha256sum -c sources.sha256; \
	python3 -B "$$dir/.copr/fetch.py" vortex-2.12.0.tar.gz vdeps; \
	tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -cf - vdeps | gzip -n -1 > vortex-deps.tar.gz; \
	rpmbuild -bs --define "_sourcedir $$work" --define "_srcrpmdir $$output" "$$spec_file"
