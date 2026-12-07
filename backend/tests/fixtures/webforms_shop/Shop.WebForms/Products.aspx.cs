using System;
using System.Linq;
using System.Web.UI;
using System.Web.UI.WebControls;
using Shop.WebForms.Services;

namespace Shop.WebForms
{
    public partial class Products : Page
    {
        private readonly ProductService service = new ProductService();

        protected void Page_Load(object sender, EventArgs e)
        {
            if (!IsPostBack)
            {
                ddlCategory.DataSource = service.Categories();
                ddlCategory.DataBind();
                BindGrid();
                rptOffers.DataSource = service.Offers();
                rptOffers.DataBind();
            }
        }

        private void BindGrid()
        {
            var items = service.ByCategory(ddlCategory.SelectedValue).ToList();
            gvProducts.DataSource = items;
            gvProducts.DataBind();
            lblCount.Text = items.Count + " products";
            ViewState["LastCategory"] = ddlCategory.SelectedValue;
        }

        protected void ddlCategory_SelectedIndexChanged(object sender, EventArgs e)
        {
            gvProducts.PageIndex = 0;
            BindGrid();
        }

        protected void gvProducts_PageIndexChanging(object sender, GridViewPageEventArgs e)
        {
            gvProducts.PageIndex = e.NewPageIndex;
            BindGrid();
        }

        protected void gvProducts_RowCommand(object sender, GridViewCommandEventArgs e)
        {
            if (e.CommandName == "AddToCart")
            {
                var id = (int)gvProducts.DataKeys[Convert.ToInt32(e.CommandArgument)].Value;
                var cart = Session["Cart"] as System.Collections.Generic.List<int> ?? new System.Collections.Generic.List<int>();
                cart.Add(id);
                Session["Cart"] = cart;
            }
        }
    }
}
