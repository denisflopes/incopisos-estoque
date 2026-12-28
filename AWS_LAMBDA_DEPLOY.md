# Hospedagem 100% na Nuvem — AWS Lambda em São Paulo (R$ 0/mês)

Esta arquitetura elimina totalmente a necessidade de manter qualquer computador ligado:
- **Região:** `sa-east-1` (**América do Sul — São Paulo**), garantindo IP brasileiro aceito pelo portal do Grupo Incopisos.
- **Motor ultrarrápido:** coleta via **HTTP puro** (`app/http_scraper.py`, ~5 segundos, sem Playwright/Chromium) e publica incrementalmente no GitHub Pages (`app/publisher.py`), reaproveitando automaticamente as fotos já em cache.
- **Agendamento:** **Amazon EventBridge Scheduler** a cada **15 minutos em horário comercial** (Seg–Sáb, 07h–20h BRT).
- **Custo real:** **R$ 0,00/mês para sempre** (*Always Free* permanente da AWS — ~0,8% da cota gratuita de 400.000 GB-s/mês da Lambda e 0,01% da cota de 14 milhões de disparos do EventBridge Scheduler).
- **Segurança:** usuário, senha do portal e token do GitHub ficam **apenas nas variáveis de ambiente criptografadas da AWS Lambda** — nunca vão para o código nem para o site público.

---

## 1. Gerar (ou atualizar) o pacote ZIP

Se você fizer qualquer alteração no código, gere o ZIP pronto para Linux Python 3.12 com:

```powershell
uv run python scripts/build_lambda_zip.py
```

O arquivo pronto será criado em:
`dist-lambda/gadia-incopisos-lambda.zip` (~2 MB).

---

## 2. Criar a função na AWS Lambda (São Paulo — `sa-east-1`)

1. Acesse o Console da AWS: https://sa-east-1.console.aws.amazon.com/lambda/home?region=sa-east-1#/functions
   *(Confira no canto superior direito se a região selecionada é **América do Sul (São Paulo) `sa-east-1`**.)*
2. Clique em **Criar função** (*Create function*):
   - **Opção:** Criar do zero (*Author from scratch*)
   - **Nome da função:** `gadia-incopisos-estoque`
   - **Runtime:** `Python 3.12`
   - **Arquitetura:** `x86_64`
   - Clique em **Criar função**.
3. Na aba **Código** (*Code*):
   - Clique em **Fazer upload de** (*Upload from*) → **Arquivo .zip**.
   - Selecione `dist-lambda/gadia-incopisos-lambda.zip` e clique em **Salvar**.
4. Na aba **Configuração** (*Configuration*) → **Configuração geral** → **Editar**:
   - **Memória:** `256 MB`
   - **Tempo limite (Timeout):** `1 min 0 seg` (`60` segundos)
   - Clique em **Salvar**.
5. Ainda em **Configuração** → **Variáveis de ambiente** (*Environment variables*) → **Editar** → adicione:

| Chave | Valor |
|---|---|
| `PORTAL_USER` | *(seu usuário do portal Incopisos)* |
| `PORTAL_PASSWORD` | *(sua senha do portal Incopisos)* |
| `PORTAL_SISTEMA` | `PED` |
| `FILTER_RELATORIO` | `Estoque` |
| `FILTER_REFERENCIA` | `EXTRA,COMERCIAL` |
| `FILTER_TAMANHO` | `Todos` |
| `FILTER_MARCA` | `INCOPISOS` |
| `GH_REPO` | `denisflopes/incopisos-estoque` |
| `GH_TOKEN` | *(seu Personal Access Token do GitHub com permissão `contents: write`)* |
| `GH_BRANCH` | `gh-pages` |

6. Clique em **Salvar**.

---

## 3. Testar com 1 clique

1. Clique na aba **Testar** (*Test*) dentro da função Lambda.
2. Clique no botão laranja **Testar** (pode deixar o JSON padrão `{}`).
3. Em ~6–8 segundos deve aparecer **Status: Succeeded** com `"statusCode": 200` e o resumo da publicação em `https://denisflopes.github.io/incopisos-estoque/`.

---

## 4. Ativar o agendamento automático (Seg–Sáb, 07h–20h BRT, a cada 15 min)

1. Acesse o **Amazon EventBridge Scheduler** em São Paulo:
   https://sa-east-1.console.aws.amazon.com/scheduler/home?region=sa-east-1#/schedules
2. Clique em **Criar agendamento** (*Create schedule*):
   - **Nome:** `gadia-estoque-15min-comercial`
   - **Padrão de ocorrência:** Agendamento recorrente (*Recurring schedule*)
   - **Tipo de agendamento:** Baseado em cron (*Cron-based schedule*)
   - **Expressão cron:**
     ```text
     0/15 7-20 ? * MON-SAT *
     ```
   - **Fuso horário (*Time zone*):** `America/Sao_Paulo` (UTC-03:00)
   - **Janela de tempo flexível (*Flexible time window*):** `Off`
   - Clique em **Próximo**.
3. Em **Selecionar destino** (*Select target*):
   - Escolha **AWS Lambda** → **Invoke**
   - Selecione a função **`gadia-incopisos-estoque`**
   - Clique em **Próximo**.
4. Em **Configurações** → **Política de repetição** (*Retry policy*): pode desativar (*Disable*) ou deixar `1` tentativa (pois ele já roda de novo em 15 min) → clique em **Próximo** → **Criar agendamento**.

Pronto! A partir desse momento:
- Você pode **desativar/excluir a tarefa agendada do seu outro PC**;
- O site **https://denisflopes.github.io/incopisos-estoque/** será atualizado sozinho na nuvem da AWS em São Paulo, de segunda a sábado das 07h às 20h, a cada 15 minutos, com custo **R$ 0,00/mês**.
