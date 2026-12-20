# nginxmatch

[![test](https://github.com/bugshunter666/nginxmatch/actions/workflows/test.yml/badge.svg)](https://github.com/bugshunter666/nginxmatch/actions/workflows/test.yml)

Says which server block and which location block answer a request, and why.

Paste it your real configuration (`nginx -T` output, includes and all), give it a
host and a URI, and it walks nginx's own matching order out loud: server_name
precedence, exact and prefix locations, `^~`, regex order, nested locations.
Every answer comes with the file and line it came from.

It never runs nginx and never makes a request. It reads the configuration and
tells you what that configuration says.

## Install

```
pipx install git+https://github.com/bugshunter666/nginxmatch
```

There is no PyPI package for this tool. The name `nginxmatch` is unclaimed on
PyPI and not ours. Install from the git URL above.

Standard library only, no network, no credentials, Python 3.8 or newer declared;
the version this was developed and tested on is 3.10.12.

## The answer that surprises people

This is a real configuration, in `tests/fixtures/nginx-T.txt`, and the first
request below is the one that catches people out: the host exists, but not on
the port they asked about.

```
$ nginxmatch --config tests/fixtures/nginx-T.txt --host example.com --uri /health
nginxmatch 0.1.0
request: host example.com  port 80  uri /health

SERVER
  no exact server_name matches
  no leading-wildcard server_name matches
  no trailing-wildcard server_name matches
  no regex server_name matches
  no server_name matched, so the default_server for port 80 answers (/etc/nginx/nginx.conf:21)
  answering server block: /etc/nginx/nginx.conf:21 (server_name _)

LOCATION
  this server block has no location blocks

RESULT
  return 301 https://$host$request_uri;  (/etc/nginx/nginx.conf:25)
  the request stops here. Variables in the response are not expanded.

NOT SIMULATED
  - map blocks are not evaluated: variables built by map keep their $name

WARNING
  no server_name matched this host: nginx answers with the default server for this port, which is probably not the block you meant.
```

Provenance: verbatim output of that command in a clone of this repo, exit code 1.

The `example.com` server block is a `listen 443` block. On port 80 the only
server is the `default_server` with `server_name _`, so the request is answered
by a redirect and `/health` never runs. Exit code 1 marks that fallback: the
request was answered, but not by a block that names this host.

## Why a prefix location can lose

Same dump, port 443. There is a `location /static/` with an `alias`, and a
`location ~* \.(jpg|jpeg|png)$` with `expires`. The file is a `.png`:

```
$ nginxmatch --config tests/fixtures/nginx-T.txt --host example.com --port 443 --uri /static/logo.png
nginxmatch 0.1.0
request: host example.com  port 443  uri /static/logo.png

SERVER
  exact server_name "example.com" matches example.com (/etc/nginx/sites-enabled/site.conf:1)
  answering server block: /etc/nginx/sites-enabled/site.conf:1 (server_name example.com www.example.com)

LOCATION
  exact match: none
  longest prefix: /static/ (/etc/nginx/sites-enabled/site.conf:20)
  first matching regex: \.(jpg|jpeg|png)$ (/etc/nginx/sites-enabled/site.conf:16)
  chosen: location ~* \.(jpg|jpeg|png)$  (/etc/nginx/sites-enabled/site.conf:16)

RESULT
  root /var/www/html;  (/etc/nginx/sites-enabled/site.conf:5)
  would serve /var/www/html/static/logo.png

ALSO IN THIS BLOCK
  expires 30d;  (/etc/nginx/sites-enabled/site.conf:17)

NOT SIMULATED
  - map blocks are not evaluated: variables built by map keep their $name
```

Provenance: verbatim output of that command in a clone of this repo, exit code 0.

The longest prefix is `/static/`, but a plain prefix does not stop the regex
pass, so the regex wins and the `alias /srv/assets/` in `/static/` is never
used. Change that block to `location ^~ /static/` and the answer changes; the
tool prints "that prefix is ^~, so regular expressions are skipped" when it does.

## Nested locations

A location inside a location is matched again, inside the winner. `/admin/x.php`
hits the outer prefix first, then the nested regex:

```
$ nginxmatch --config tests/fixtures/nginx-T.txt --host example.com --port 443 --uri /admin/x.php
nginxmatch 0.1.0
request: host example.com  port 443  uri /admin/x.php

SERVER
  exact server_name "example.com" matches example.com (/etc/nginx/sites-enabled/site.conf:1)
  answering server block: /etc/nginx/sites-enabled/site.conf:1 (server_name example.com www.example.com)

LOCATION
  exact match: none
  longest prefix: /admin/ (/etc/nginx/sites-enabled/site.conf:24)
  no regex matched
  so the longest prefix answers
  inside /admin/: exact match: none
  inside /admin/: longest prefix: none
  inside /admin/: first matching regex: \.php$ (/etc/nginx/sites-enabled/site.conf:25)
  chosen: location ~ \.php$  (/etc/nginx/sites-enabled/site.conf:25)

RESULT
  return 403;  (/etc/nginx/sites-enabled/site.conf:26)
  the request stops here. Variables in the response are not expanded.

NOT SIMULATED
  - map blocks are not evaluated: variables built by map keep their $name
```

Provenance: verbatim output of that command in a clone of this repo, exit code 0.

## On a real server

```
sudo nginx -T > /tmp/nginx-dump.txt
nginxmatch --config /tmp/nginx-dump.txt --host example.com --port 443 --uri /admin/x.php
```

Or pipe it, without writing a file:

```
sudo nginx -T | nginxmatch --config - --host example.com --port 443 --uri /
```

`nginx -T` prints every file it reads, each one after a
`# configuration file /path:` line. nginxmatch reads that format, so the file
and line it reports are the file and line in your real configuration, numbered
from the top of that file.

Options:

| Option | Meaning |
|---|---|
| `--config` | a config file, or `-` to read `nginx -T` output from stdin |
| `--host` | the Host header, e.g. `example.com` (required) |
| `--port` | the port the connection arrived on, default `80` |
| `--uri` | the request URI, default `/`; a query string is allowed |
| `--json` | machine-readable output |

## Exit codes

| Code | Meaning |
|---|---|
| 0 | answered: a `server_name` matched this host |
| 1 | answered, but by the `default_server` (or the first block on the port): probably not the block you meant. Also used when nothing listens on the port you asked about |
| 2 | refused: the file cannot be read, or it is not valid nginx configuration (the error names the file and line) |
| 3 | usage: missing `--host`, a URI that does not start with `/`, or an unknown flag |

## What it does not simulate

The answer is only as good as what it can read. It says so, in the output,
rather than guessing:

- **`if` blocks** are not evaluated. nginx evaluates them per request, and they
  can change the answer.
- **`rewrite`** is not simulated. A rewrite can restart location matching.
- **`map`** is not evaluated. Variables built by a map keep their `$name`.
- **Variables** (`$host`, `$request_uri`, `$uri`, `$remote_addr`) are not
  expanded. Paths containing them are shown with the variable in place.
- **Upstreams and DNS** are never resolved, and no request is made. `proxy_pass`
  is reported, not followed.
- **`include`** is read only when the included file is in the dump. `nginx -T`
  includes them; a single `nginx.conf` on its own does not.
- **Regexes** are evaluated with Python's `re`, not PCRE. The common cases match;
  PCRE-only syntax (possessive quantifiers, `\K`, some lookarounds) may not.
- **The filesystem** is never touched. `try_files` reports the paths it would
  try, not which one exists.
- **Other directives** in the winning location (`expires`, `add_header`,
  `limit_req`, `ssl_certificate` and so on) are listed under `ALSO IN THIS
  BLOCK`, but their effect on the request is not modelled.

## Tests

```
git clone https://github.com/bugshunter666/nginxmatch
cd nginxmatch
python -m unittest discover -s tests
```

37 tests: the parser (dump markers, quoting, comments, the three refusal cases),
server_name precedence (exact, both wildcard forms, regex, default_server, first
block), the location algorithm (exact, `^~`, regex order, longest prefix,
nested), resolution (`return`, `proxy_pass`, `root` and `index`, `alias`,
`try_files` with a status and with a named location), every exit code, JSON
output, reading a dump from stdin, and a query string that must not change the
location that matches.

## License

MIT. See `LICENSE`.
