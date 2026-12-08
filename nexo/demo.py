from datetime import date


def seed_demo(store):
    """Dados fictícios, adicionados somente por ação explícita do usuário."""
    products=[
        ('7896609547335','860252','Batom hidratante · Nude','48603','58603'),
        ('7896609550403','866893','Corretivo matte · Alta cobertura 1.5','771302',''),
        ('7896609551820','151','Gel de limpeza facial · 250 ml','312101',''),
        ('7896609549827','867352','Sabonete esfoliante facial · 100 ml','5835',''),
        ('7896609551387','871895','Lápis lábios e olhos · Chocolate','49805',''),
        ('7896609548882','863263','Batom hidratante · Rosé','',''),
    ]
    for ean,source,description,normal,tester in products:
        if normal:
            store.save_product(dict(supplier='PAYOT',ean=ean,source_code=source,description=description,normal_code=normal,tester_code=tester))
    specs=[('DEMO-001','Loja Aurora · Fortaleza','Centro de Fortaleza',products[:3],[12,6,6]),
           ('DEMO-002','Loja Aurora · Recife','Shopping Recife',products[2:5],[6,12,6]),
           ('DEMO-003','Loja Aurora · Natal','Centro de Natal',[products[0],products[-1]],[12,6]),
           ('DEMO-004','Loja Aurora · João Pessoa','Manaíra',products[:2],[6,6])]
    count=0
    for reference,name,destination,items,quantities in specs:
        parsed={'items':[dict(row=i+2,ean=p[0],source_code=p[1],description=p[2],target_code='',sale_qty=q,bonus_qty=0,input_errors=[]) for i,(p,q) in enumerate(zip(items,quantities))]}
        metadata=dict(reference=reference,client_name=name,cnpj='11222333000181',client_code='DEMO001',client_shop='01',supplier='PAYOT',destination=destination,delivery_date=date.today().isoformat(),note=f'DEMONSTRAÇÃO · {destination}',modalities=['normal'])
        result=store.import_orders(parsed,metadata,'exemplo-demonstracao.xlsx',True)
        count+=0 if result['duplicate'] else len(result['ids'])
    return count
