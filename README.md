# nginxmatch

Says which server block and which location block answer a request, and why.

```
pipx install nginxmatch
```

## Example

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

```

MIT. Source and issues: https://github.com/bugshunter666/nginxmatch
