# mymoodle

CLI pessoal e só de leitura para o Moodle da faculdade, pela API oficial (Moodle Mobile Web Service). Não escreve nada no Moodle. Não faz scraping.

Testada com respostas simuladas e com uma conta real de aluno (Moodle 4.5). Funciona só se a tua faculdade tiver o Moodle Mobile Web Service ligado para alunos; se não tiver, não há nada a fazer pela API oficial.

Aviso: projeto não oficial, sem ligação ao Moodle nem a nenhuma universidade. Usa-o só com a tua conta e confirma que as regras da tua faculdade permitem acesso automatizado. A password nunca é guardada; o token fica no Keychain do sistema.

## Instalar

Cria o venv fora do iCloud (na Desktop o macOS marca o `.pth` do modo editável como `hidden` e o Python ignora-o):

```bash
cd mymoodle
python3 -m venv ~/.local/share/mymoodle/venv
~/.local/share/mymoodle/venv/bin/pip install -e ".[dev]"
ln -sf ~/.local/share/mymoodle/venv/bin/mymoodle ~/.local/bin/mymoodle
mymoodle --help
```

Os comandos abaixo assumem `mymoodle` no PATH; os testes correm com `~/.local/share/mymoodle/venv/bin/pytest`.

## Obter o token

A página `/user/managetoken.php` pode aparecer vazia: só lista tokens que já existem. O token do Moodle Mobile cria-se no login, como a app oficial faz. `mymoodle auth login` pede utilizador e password (escondida), faz esse pedido a `/login/token.php`, valida o token com `core_webservice_get_site_info` e guarda-o no Keychain. A password não é guardada.

Se a conta usar SSO e não tiver password local, o login falha com `invalidlogin` ou com aviso de redirecionamento. Nesse caso, se já tiveres um token, usa `mymoodle auth login --token` (prompt escondido). Sem token não há API oficial e a CLI não serve.

Teste manual com curl (o token fica no histórico do shell, usa uma variável):

```bash
curl -G "https://moodle.a-tua-faculdade.pt/webservice/rest/server.php" \
  --data-urlencode "wstoken=O_TEU_TOKEN" \
  --data-urlencode "wsfunction=core_webservice_get_site_info" \
  --data-urlencode "moodlewsrestformat=json"
```

## Comandos

```text
mymoodle auth login [--token]   guarda URL (config) e token (Keychain)
mymoodle auth logout            apaga o token
mymoodle whoami                 core_webservice_get_site_info + que funções tens abertas
mymoodle courses [--all]        core_enrol_get_users_courses (só cursos ativos por defeito)
mymoodle deadlines [--days 30]  core_calendar_get_calendar_events (cai para a vista de próximos)
mymoodle course <id>            core_course_get_contents, por secção
mymoodle files <id>             lista ficheiros; só descarrega com --download
mymoodle notifications          message_popup_get_popup_notifications, se estiver aberta
mymoodle set-dest <pasta>       pasta do sync (por defeito ~/Documents/Faculdade-Moodle)
mymoodle sync                   descarrega tudo organizado
mymoodle update                 tudo de uma vez: todos os cursos, fundidos por disciplina, sem perguntas
```

## Organizar as disciplinas: `sync`

```bash
mymoodle sync --dry-run   # mostra o plano, não escreve nada
mymoodle sync             # pede confirmação; --yes dispensa
mymoodle update           # sync --all --yes + arruma pastas antigas 'Nome (ID)'
```

Resultado:

```text
Faculdade-Moodle/
  Algoritmos e Estruturas de Dados/
    _indice.md                      secções, ficheiros e ligações
    01 - Semana 1 Listas Filas/
      slides1.pdf
```

Ficheiros que já existem com o mesmo tamanho são saltados. Os maiores que `--max-mb` (200) também. Nomes são limpos e nada é escrito fora da pasta de destino. Opções úteis: `--course <id>` (repetível), `--all` (inclui cursos terminados).

## Erros

| Mensagem | Causa |
| --- | --- |
| `invalidtoken` | token errado ou expirado: `auth login` outra vez |
| `accessexception` | a faculdade não abriu essa função aos alunos (normal) |
| `invalidparameter` | ID de curso errado |
| `webservicesnotenabled`, `servicenotavailable` | sem API oficial para ti |
| Resposta não é JSON | rede/VPN, SSO, CAPTCHA ou manutenção |

## Testes

```bash
.venv/bin/pytest -q
.venv/bin/ruff check src tests
```
