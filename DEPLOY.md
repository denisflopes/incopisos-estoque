# Como Colocar Online com Custo Zero (R$ 0/mês) e Risco Zero de Vazamento de Senha

Esta arquitetura usa **GitHub Actions + GitHub Pages**:
- Seu **usuário e senha nunca vão para o código nem para o site publicado** — eles ficam **somente** nos *GitHub Secrets* (cofre criptografado do GitHub).
- O site online contém **apenas** o painel visual, os dados dos pisos (`stock.json`), as fotos e as planilhas Excel/CSV. Não existe botão de login, não existe `.env`, e ninguém consegue extrair sua senha de forma alguma.
- Em repositório público do GitHub, tanto o robô de 15 em 15 minutos quanto o site com HTTPS são **100% gratuitos e ilimitados**, sem precisar cadastrar cartão de crédito.

---

## Passo a Passo (leva ~5 minutos)

### 1. Criar uma conta e um repositório no GitHub
1. Acesse https://github.com e crie uma conta gratuita (se ainda não tiver).
2. Clique em **New repository** (Novo repositório).
3. Nomeie como `incopisos-estoque`, deixe como **Public** e clique em **Create repository**.

### 2. Enviar os arquivos do projeto (sem o `.env`!)
> **Atenção:** o arquivo `.env` e a pasta `data/` **NUNCA** devem ser enviados para o GitHub (eles já estão bloqueados no `.gitignore`).

Se enviar manualmente pela interface do GitHub (**uploading an existing file**), envie apenas:
- `pyproject.toml`, `README.md`, `DEPLOY.md`, `.gitignore`, `.env.example`
- pasta `app/`
- pasta `scripts/`
- pasta `.github/workflows/update-stock.yml`

*(Nunca envie o arquivo `.env`!)*

### 3. Guardar Login e Senha no cofre do GitHub (Secrets)
1. No seu repositório, clique na aba **Settings** (Configurações).
2. No menu esquerdo, clique em **Secrets and variables** → **Actions**.
3. Clique em **New repository secret** e crie dois segredos:
   - Name: `PORTAL_USER` → Secret: *(seu usuário do portal Incopisos)*
   - Name: `PORTAL_PASSWORD` → Secret: *(sua senha do portal Incopisos)*

> Depois de salvos, nem você consegue visualizar o texto da senha novamente — o GitHub criptografa e mascara automaticamente qualquer tentativa de exibição nos logs.

### 4. Ativar o GitHub Pages
1. Ainda em **Settings**, no menu esquerdo clique em **Pages**.
2. Em **Build and deployment → Source**, selecione **GitHub Actions**.

### 5. Rodar a primeira publicação
1. Clique na aba **Actions** no topo do repositório.
2. Clique em **Atualizar Estoque Incopisos (15 min)** no menu lateral.
3. Clique em **Run workflow** → **Run workflow** (botão verde).
4. Aguarde ~1 minuto até ficar verde. O link público com HTTPS vai aparecer pronto no próprio resumo do workflow, no formato:
   `https://SEU-USUARIO.github.io/incopisos-estoque/`

A partir daí, o GitHub atualiza o estoque sozinho a cada **15 minutos** e você pode abrir o link de qualquer celular, tablet ou PC!

---

## Opcional: Se quiser restringir também o acesso ao site só para 2 pessoas
Caso no futuro queira que só 2 e-mails específicos consigam sequer abrir o link:
- Deixe o repositório **Privado**, ajuste o cron para horário comercial (`*/15 10-23 * * 1-6` em UTC = 07h–20h seg–sáb em Brasília, ficando bem abaixo dos 2.000 min/mês grátis) e publique a pasta `dist/` no **Cloudflare Pages** com **Cloudflare Access** (grátis para até 50 usuários por código no e-mail).
