using System;
using System.Collections.Generic;
using System.Web.UI;

namespace Shop.WebForms.Controls
{
    public partial class Cart : UserControl
    {
        protected void Page_Load(object sender, EventArgs e)
        {
            var cart = Session["Cart"] as List<int>;
            litCount.Text = (cart == null ? 0 : cart.Count).ToString();
        }
    }
}
