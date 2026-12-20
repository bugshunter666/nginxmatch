import unittest

from nginxmatch.match import MatchError, pick_location, pick_server, servers
from nginxmatch.parse import ConfigError, parse
from nginxmatch.resolve import resolve

SIMPLE = """
http {
    server {
        listen 80;
        server_name example.com;
        location / { return 200 "root"; }
    }
}
"""


def config_of(text):
    return parse(text)


class ParseTests(unittest.TestCase):
    def test_dump_markers_give_file_and_line(self):
        dump = ("# configuration file /etc/nginx/nginx.conf:\n"
                "http {\n"
                "    server {\n"
                "        listen 80;\n"
                "    }\n"
                "}\n"
                "# configuration file /etc/nginx/conf.d/a.conf:\n"
                "server {\n"
                "    listen 8080;\n"
                "}\n")
        config = parse(dump)
        self.assertEqual(config.files, ["/etc/nginx/nginx.conf", "/etc/nginx/conf.d/a.conf"])
        inner = config.blocks[0].children[0]
        self.assertEqual(inner.name, "server")
        self.assertEqual(inner.where, "/etc/nginx/nginx.conf:2")
        self.assertEqual(inner.children[0].where, "/etc/nginx/nginx.conf:3")
        top = config.blocks[1]
        self.assertEqual(top.where, "/etc/nginx/conf.d/a.conf:1")

    def test_comments_and_quotes(self):
        text = 'http {\n  server {\n    server_name "a b";  # trailing comment\n  }\n}\n'
        config = parse(text)
        name = config.blocks[0].children[0].children[0]
        self.assertEqual(name.args, ["a b"])

    def test_unclosed_block_is_refused(self):
        with self.assertRaises(ConfigError) as caught:
            parse("server {\n  listen 80;\n")
        self.assertIn("never closed", str(caught.exception))

    def test_missing_semicolon_is_refused(self):
        with self.assertRaises(ConfigError) as caught:
            parse("server {\n  listen 80\n}\n")
        self.assertIn("no ';'", str(caught.exception))

    def test_unexpected_close_is_refused(self):
        with self.assertRaises(ConfigError):
            parse("}\n")


class ServerTests(unittest.TestCase):
    def test_ports_and_names(self):
        config = config_of("""
http {
    server { listen 443 ssl; server_name a.example.com; }
    server { listen [::]:80; server_name b.example.com; }
    server { listen 127.0.0.1:8080; server_name c.example.com; }
    server { server_name d.example.com; }
}
""")
        found = servers(config)
        self.assertEqual([s.ports for s in found], [[443], [80], [8080], [80]])
        self.assertEqual(found[0].names, ["a.example.com"])

    def test_exact_beats_wildcard(self):
        config = config_of("""
http {
    server { listen 80; server_name *.example.com; }
    server { listen 80; server_name www.example.com; }
}
""")
        chosen, trace, matched = pick_server(servers(config), 80, "www.example.com")
        self.assertTrue(matched)
        self.assertEqual(chosen.names, ["www.example.com"])

    def test_leading_wildcard(self):
        config = config_of("""
http {
    server { listen 80; server_name *.example.com; }
    server { listen 80; server_name *.com; }
}
""")
        chosen, _trace, matched = pick_server(servers(config), 80, "deep.sub.example.com")
        self.assertTrue(matched)
        self.assertEqual(chosen.names, ["*.example.com"])

    def test_regex_name(self):
        config = config_of("""
http {
    server { listen 80; server_name example.com; }
    server { listen 80; server_name ~^shop\\..+\\.example\\.com$; }
}
""")
        chosen, _trace, matched = pick_server(servers(config), 80, "shop.de.example.com")
        self.assertTrue(matched)
        self.assertIn("shop", chosen.names[0])

    def test_default_server_when_nothing_matches(self):
        config = config_of("""
http {
    server { listen 80; server_name first.example.com; }
    server { listen 80 default_server; server_name _; }
}
""")
        chosen, _trace, matched = pick_server(servers(config), 80, "nope.example.net")
        self.assertFalse(matched)
        self.assertEqual(chosen.names, ["_"])

    def test_first_server_when_no_default(self):
        config = config_of("""
http {
    server { listen 80; server_name a.example.com; }
    server { listen 80; server_name b.example.com; }
}
""")
        chosen, _trace, matched = pick_server(servers(config), 80, "zzz.example.net")
        self.assertFalse(matched)
        self.assertEqual(chosen.names, ["a.example.com"])

    def test_no_server_on_port(self):
        config = config_of(SIMPLE)
        with self.assertRaises(MatchError):
            pick_server(servers(config), 8443, "example.com")

    def test_servers_from_included_files_are_found(self):
        dump = ("# configuration file /etc/nginx/nginx.conf:\n"
                "http {\n  include /etc/nginx/conf.d/*.conf;\n}\n"
                "# configuration file /etc/nginx/conf.d/a.conf:\n"
                "server {\n  listen 80;\n  server_name a.example.com;\n}\n")
        found = servers(parse(dump))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].names, ["a.example.com"])


class LocationTests(unittest.TestCase):
    def server(self, locations):
        config = config_of("http { server { listen 80; server_name x; %s } }" % locations)
        return servers(config)[0]

    def test_exact_match_wins(self):
        server = self.server('location = /a { } location /a { } location ~ ^/a { }')
        chosen, trace = pick_location(server.block, "/a")
        self.assertEqual(chosen.modifier, "=")
        self.assertIn("exact match", trace[0])

    def test_caret_tilde_skips_regex(self):
        server = self.server('location ^~ /static/ { } location ~ \\.png$ { }')
        chosen, trace = pick_location(server.block, "/static/logo.png")
        self.assertEqual(chosen.pattern, "/static/")
        self.assertIn("regular expressions are skipped", " ".join(trace))

    def test_regex_beats_plain_prefix(self):
        server = self.server('location /static/ { } location ~ \\.png$ { }')
        chosen, _trace = pick_location(server.block, "/static/logo.png")
        self.assertEqual(chosen.modifier, "~")

    def test_first_regex_in_file_order(self):
        server = self.server('location ~ \\.png$ { } location ~ logo { }')
        chosen, _trace = pick_location(server.block, "/logo.png")
        self.assertEqual(chosen.pattern, "\\.png$")

    def test_longest_prefix_fallback(self):
        server = self.server('location / { } location /api/ { }')
        chosen, _trace = pick_location(server.block, "/api/v1/x")
        self.assertEqual(chosen.pattern, "/api/")

    def test_nested_location_is_used(self):
        server = self.server('location /admin/ { location ~ \\.php$ { return 403; } }')
        chosen, trace = pick_location(server.block, "/admin/x.php")
        self.assertEqual(chosen.modifier, "~")
        self.assertTrue(any(line.startswith("inside /admin/") for line in trace))


class ResolveTests(unittest.TestCase):
    def run_case(self, text, uri, host="x", port=80):
        config = config_of(text)
        server, _trace, _matched = pick_server(servers(config), port, host)
        location, _lt = pick_location(server.block, uri)
        return resolve(config, server, location, uri)

    def test_return(self):
        result = self.run_case("http { server { listen 80; server_name x; "
                               'location / { return 301 https://example.com; } } }', "/")
        self.assertIn("return 301 https://example.com;", result.lines[0])

    def test_proxy_pass_is_reported_not_followed(self):
        result = self.run_case("http { server { listen 80; server_name x; "
                               "location / { proxy_pass http://127.0.0.1:3000; } } }", "/")
        self.assertIn("proxy_pass http://127.0.0.1:3000;", result.lines[0])
        self.assertIn("Nothing was contacted", result.lines[1])

    def test_root_and_index(self):
        result = self.run_case("http { server { listen 80; server_name x; root /var/www; "
                               "index index.html; location / { } } }", "/docs/")
        self.assertEqual(result.served, "/var/www/docs/")

    def test_alias(self):
        result = self.run_case("http { server { listen 80; server_name x; "
                               "location /static/ { alias /srv/assets/; } } }", "/static/a.css")
        self.assertEqual(result.served, "/srv/assets/a.css")

    def test_try_files_status_fallback(self):
        result = self.run_case("http { server { listen 80; server_name x; root /var/www; "
                               "location / { try_files $uri $uri/ =404; } } }", "/missing")
        self.assertIn("/var/www/missing, then /var/www/missing/, then status 404",
                      result.lines[-2])

    def test_try_files_named_location(self):
        result = self.run_case("http { server { listen 80; server_name x; root /var/www; "
                               "location / { try_files $uri @app; } "
                               "location @app { proxy_pass http://127.0.0.1:9000; } } }", "/x")
        self.assertTrue(any("named location @app" in line for line in result.lines))
        self.assertTrue(any("127.0.0.1:9000" in line for line in result.lines))

    def test_also_lists_directives_in_the_block(self):
        result = self.run_case("http { server { listen 80; server_name x; root /var/www; "
                               "location /img/ { expires 30d; } } }", "/img/a.png")
        self.assertTrue(any("expires 30d;" in line for line in result.also))


if __name__ == "__main__":
    unittest.main()
